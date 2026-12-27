# 群聊历史上下文改造方案

**日期：** 2026-05-20  
**背景：** agno 的 session/memory 体系为一对一私聊设计，群聊场景下存在多个根本性矛盾，需要改造。

---

## 问题根源

### agno 的设计假设

agno 整个记忆体系假设 **一个 session 对应一个 user**：

- `user_memory`：按 `user_id` 存储个人记忆
- `session_context`：按 `session_id` 存储会话摘要
- `sessions.runs`：upsert 时用 `user_id` 做写保护（`WHERE user_id = ? OR user_id IS NULL`）

### 群聊场景的核心问题：`user_id` 身兼二职

agno 的 `user_id` 同时承担：
1. **sessions 表写保护**（防止别人覆盖你的 session）
2. **user_memory 归属**（这条记忆属于哪个用户）

群聊里多个成员轮流发消息，每次 `arun()` 的 `user_id` 都是当前发言者。而 sessions 表的 upsert WHERE 条件：

```sql
ON CONFLICT (session_id) DO UPDATE SET ...
WHERE user_id = :current_user_id OR user_id IS NULL
```

**结果：第一个发言者的 user_id 写入后，后续其他发言者的 upsert 全部静默失败，sessions.runs 永远不更新。**

---

## 最终方案：最小改动

### 核心：session_user_id 在同一 session 内固定

群聊的 `user_id` 固定为群组 id，不随发言者变化，保证 sessions.runs upsert 始终正常。

修复后 agno 自身的历史机制完全可用：
- `sessions.runs` 正常累积，每条消息含发言者 sender_tag，原文完整保留
- `session_context` 摘要正常更新（按群组 id 存储，群共享）
- `add_history_to_context` + `num_history_runs` 机制正常工作

无需从 teamchat server 额外拉取消息历史。

### 改动一：process_message() 私聊/群聊分支

```python
async def process_message(client: TeamchatClient, msg: ChatMessage) -> None:
    ...
    # session_id：私聊以用户 id 隔离，群聊以群组 id 隔离
    session_id = f"direct:{msg.from_user}" if msg.is_direct() else f"group:{msg.to}"

    # session_user_id：必须在同一 session 内保持固定
    # 私聊固定为发消息的用户，群聊固定为群组 id
    session_user_id = msg.from_user if msg.is_direct() else msg.to

    await agent.arun(
        input_with_sender,
        session_id=session_id,
        user_id=session_user_id,
    )
```

**状态：已实施 ✅**

### 改动二：群聊禁用 user_memory 和 user_profile

群聊的 `user_id = 群组 id`，user_memory 和 user_profile 挂在群组 id 下没有意义，禁用避免写入垃圾数据：

```python
learning=LearningMachine(
    user_memory=UserMemoryConfig(mode=LearningMode.ALWAYS) if is_direct else False,
    user_profile=UserProfileConfig(mode=LearningMode.ALWAYS) if is_direct else False,
    session_context=SessionContextConfig(mode=LearningMode.AGENTIC),
    entity_memory=EntityMemoryConfig(mode=LearningMode.AGENTIC),
)
```

**状态：待实施**

---

## 改造后各表影响分析

| 表 | user_id 用途 | 群聊 user_id=群组id 的影响 |
|----|------------|--------------------------|
| agno_sessions | 写保护条件 | ✅ 修复后正常，upsert 稳定 |
| agno_learnings (session_context) | 只按 session_id 查 | ✅ 无影响 |
| agno_learnings (user_memory) | 主查询 key | ✅ 已禁用，无垃圾数据 |
| agno_learnings (entity_memory) | namespace=global 时不用 user_id | ✅ 无影响 |
| agno_memories | 旧 memory 体系，未使用 | ✅ 无影响 |
| agno_traces | 审计过滤字段 | ✅ 按群组 id 查即可看到所有群聊 trace |
| agno_approvals | 附属字段，未使用 HITL | ✅ 无影响 |

---

## 群聊上下文效果

修复后，群聊 session 里 agent 能感知到：

| 来源 | 内容 | 质量 |
|------|------|------|
| `sessions.runs`（最近 N 次） | 群里每条消息原文 + 发言者 sender_tag | 精确，含"谁说了什么" |
| `session_context` 摘要 | 群里发生了什么的 LLM 提炼 | 压缩版，有信息损耗 |

两者互补：历史窗口内（10 次 run）有精确原文，更早的历史有摘要兜底。

---

## 可选扩展：群聊 per-user 知识提炼

基础方案中群聊 `user_memory` 和 `user_profile` 均被禁用（user_id 固定为群组 id），无法从群聊消息中积累个人记忆。可通过自定义 `GroupPerUserStore` 补回：

### user_memory vs user_profile

| | user_memory | user_profile |
|--|------------|-------------|
| 存储形式 | **非结构化**：任意观察、事件、偏好（列表） | **结构化**：固定字段（name, role 等 schema 定义） |
| 内容举例 | "喜欢简洁的回答"、"正在开发 teamchat 项目" | name: "杨旭", role: "产品负责人" |
| 更新方式 | 追加/修改条目，历史保留 | 覆盖更新字段值 |
| 适合存什么 | 动态积累的观察、习惯、上下文 | 相对稳定的身份信息 |

两者都值得从群聊消息里提炼，互补关系：user_profile 存稳定身份事实，user_memory 存动态观察。

### 实现思路

实现 `LearningStore` 协议，在 `aprocess()` 里解析本次 run 中各发言者的内容，分别归档到各自真实 user_id 的 user_memory 和 user_profile：

```python
class GroupPerUserStore:
    """群聊 per-user 知识提炼：从群聊消息里识别发言者，
    同时归档到各自的 user_memory（动态观察）和 user_profile（身份信息）。
    """

    learning_type = "group_per_user"
    schema = None
    was_updated = False

    def __init__(self, user_memory_store=None, user_profile_store=None):
        self.user_memory_store = user_memory_store
        self.user_profile_store = user_profile_store

    def recall(self, **kwargs):
        return None  # 不注入 prompt，只做归档

    async def arecall(self, **kwargs):
        return None

    def process(self, messages, **kwargs):
        pass

    async def aprocess(self, messages, user_id=None, agent_id=None, **kwargs):
        """解析本次 run 消息里的各发言者，分别存入其 user_memory 和 user_profile。"""
        for msg in messages:
            if msg.role == "user" and msg.content:
                from_user = _parse_from_user(msg.content)  # 解析 [from: name (id)]
                if from_user and from_user != user_id:
                    session_id = f"direct:{from_user}"
                    # 1. 动态观察、习惯、偏好 → user_memory
                    if self.user_memory_store:
                        await self.user_memory_store.aprocess(
                            messages=[msg],
                            user_id=from_user,
                            session_id=session_id,
                        )
                    # 2. 结构化身份信息（角色、职责、背景）→ user_profile
                    if self.user_profile_store:
                        await self.user_profile_store.aprocess(
                            messages=[msg],
                            user_id=from_user,
                            session_id=session_id,
                        )

    def build_context(self, data):
        return ""

    def get_tools(self, **kwargs):
        return []

    async def aget_tools(self, **kwargs):
        return []
```

接入方式：

```python
LearningMachine(
    user_memory=False,    # 群聊禁用默认 user_memory（user_id 为群组 id）
    user_profile=False,   # 群聊禁用默认 user_profile（同上）
    custom_stores={
        "group_per_user": GroupPerUserStore(
            user_memory_store=...,
            user_profile_store=...,
        )
    } if is_group else None,
)
```

**效果：**
- agent 在私聊时能感知到"yangxu 在群里提到过他是产品负责人"（user_profile）
- agent 在私聊时能感知到"yangxu 最近在关注 WebSocket 性能问题"（user_memory）
- 群聊和私聊的个人记忆打通

**优先级：** 可选，基础方案不依赖此功能。

---

## 业界调研

**没有主流框架真正把"多真实用户群聊"当作一等公民设计。**

| 框架 | 它的"group chat"是什么 | 差距 |
|------|----------------------|------|
| AutoGen | 多 AI agent 互相协作 | 用户只有一个 |
| Semantic Kernel | 多 AI agent + 可选单个 human | 同上 |
| CrewAI | 多 agent 分工完成任务 | 没有对话概念 |
| LangGraph | 图状态机 | 无内置 per-user 记忆 |
| agno Team | Leader + Members AI 协作 | 解决 AI 间分工，不解决多用户群聊 |

最接近本需求的是 2026-03 学术论文 **GroupGPT**（arxiv 2603.01059），提出小模型判断介入时机 + 大模型生成回复的分层架构，尚无生产级实现。

本方案通过修复 agno sessions upsert 问题，让 agno 自身的历史机制直接承担群聊上下文管理职责，无需额外引入外部依赖。
