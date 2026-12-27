## Agno Learning 机制详解

### 整体架构

Learning 系统的核心是 **`LearningMachine`**，它是一个统一的调度器，内部管理多个 **Store（存储模块）**，每个 Store 负责一类学习内容。

```
Agent.arun()
    ↓
LearningMachine
    ├── UserProfileStore     用户结构化画像
    ├── UserMemoryStore      用户非结构化记忆
    ├── SessionContextStore  会话上下文/进度
    ├── EntityMemoryStore    第三方实体知识图谱
    ├── LearnedKnowledgeStore 可复用洞察（向量存储）
    └── DecisionLogStore     决策日志（Phase 2，暂未完成）
```

---

### 四种学习模式（LearningMode）

这是最核心的概念，控制"什么时候存"：

| 模式 | 含义 |
|------|------|
| `ALWAYS` | 每次 run 结束后**自动**提取并存储，不需要 agent 参与 |
| `AGENTIC` | agent **自己决定**什么时候调工具写入（给 agent 工具，由它主动触发） |
| `PROPOSE` | agent 先**提议**要存什么，人类确认后才存（需要多轮对话） |
| `HITL` | Human-in-the-Loop，预留给 Phase 2，暂未实现 |

---

### 六个学习存储模块

#### 1. UserProfile（用户画像）
- **存什么**：结构化字段——名字、偏好、自定义属性
- **Scope**：按 `user_id` 隔离
- **默认模式**：`ALWAYS`（每次对话后自动分析提取）
- **典型场景**：记住"yangxu 喜欢用 Python" 这类结构化事实

#### 2. UserMemory（用户非结构化记忆）
- **存什么**：不适合放进 Profile 的零散观察（"今天他说他在赶 deadline"）
- **Scope**：按 `user_id` 隔离，**跨 session 持久化**
- **默认模式**：`ALWAYS`
- **支持操作**：add / update / delete（clear 默认关闭，危险）
- **典型场景**：这就是我们之前用的 `enable_agentic_memory` 背后对应的东西

#### 3. SessionContext（会话上下文）
- **存什么**：当前 session 的目标、进度、摘要——类似"工作日志"
- **Scope**：按 `session_id` 隔离
- **特殊行为**：**增量更新**，不是每次重写，而是在上一次的基础上叠加
- **可选 planning 模式**：额外追踪 goal / plan / progress 三个字段
- **典型场景**：长对话压缩、断点续跑

#### 4. EntityMemory（实体知识图谱）
- **存什么**：关于第三方实体（项目、公司、人物、系统）的知识
- **Scope**：受 `namespace` 控制（`user` 私有 / `global` 共享 / 自定义）
- **数据结构**：
  - `properties`：键值对属性
  - `facts`：语义记忆（"teamchat 后端用 Node.js"）
  - `events`：事件记忆（"2026-05-18 完成 Python SDK 联调"）
  - `relationships`：图关系（"yangxu 是 teamchat 的负责人"）
- **典型场景**：构建项目/团队的知识图谱

#### 5. LearnedKnowledge（可复用洞察）
- **存什么**：通用的、可跨 session / 用户共享的经验和模式
- **存储方式**：**向量存储**（语义检索），不是 SQL
- **默认模式**：`AGENTIC`（agent 主动保存，不自动提取）
- **必须配合 knowledge base 使用**（不传 knowledge 就无法运行）
- **典型场景**："解决这类问题的最佳实践"之类的知识沉淀

#### 6. DecisionLog（决策日志）
- **存什么**：agent 做出的决策 + 推理过程
- **状态**：⚠️ Phase 2，代码骨架存在但尚未完整实现

---

### 生命周期：一次对话的学习流程

```
arun() 开始
    ↓
1. recall()         从所有 Store 拉取已有记忆
    ↓
2. build_context()  格式化成文本，注入 system prompt
    ↓
3. LLM 推理
    ↓
4. process()        用对话历史提取新学习内容，写回各 Store
    ↓
arun() 结束
```

---

### 如何在 Agent 里使用

**最简用法（直接 `learning=True`）：**
```python
from agno.agent import Agent
from agno.db.sqlite import SqliteDb
from agno.learn.machine import LearningMachine

agent = Agent(
    model="anthropic:claude-sonnet-4-6",
    db=SqliteDb(db_file="agent.db"),
    learning=LearningMachine(
        user_memory=True,      # 自动记住用户信息
        session_context=True,  # 自动维护会话摘要
    ),
    add_learnings_to_context=True,  # 把记忆注入 prompt
)
```
**精细控制（用 Config）：**
```python
from agno.learn.config import UserMemoryConfig, LearningMode

agent = Agent(
    learning=LearningMachine(
        user_memory=UserMemoryConfig(
            mode=LearningMode.AGENTIC,     # agent 主动决定写什么
            enable_agent_tools=True,
            instructions="只记录技术偏好和决策，不记录日常闲聊"
        ),
        session_context=SessionContextConfig(
            enable_planning=True,          # 追踪目标/计划/进度
        ),
    ),
    add_learnings_to_context=True,
)
```

---

### Learning vs 旧记忆参数的关系

| 旧参数 | 对应 Learning 等价 |
|--------|-------------------|
| `enable_agentic_memory=True` | `learning=LearningMachine(user_memory=True)` + mode=AGENTIC |
| `update_memory_on_run=True` | mode=ALWAYS |
| `add_memories_to_context=True` | `add_learnings_to_context=True` |

旧参数还可以用，但 `LearningMachine`是新的统一接口，更灵活，支持多个 Store 并行。

---

### Curator：记忆维护

`LearningMachine` 还内置了 `Curator`，用于记忆健康维护：

```python
# 清理过期记忆
agent.learning.curator.prune(user_id="yangxu", max_age_days=90)

# 去重
agent.learning.curator.deduplicate(user_id="yangxu")
```

---

总结一句话：**Agno 的 learning 机制是一个多维度的分类持久化系统，用 LearningMachine 统一协调，核心是"在哪里存、怎么触发、何时注入"三个问题**。我们目前的 teamchat_agent 只用到了最基础的 `enable_agentic_memory`，还有很大的提升空间。🐾
