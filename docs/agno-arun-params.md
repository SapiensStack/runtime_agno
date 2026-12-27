# Agno `agent.arun()` 参数说明

> 基于 agno SDK 源码整理，版本：`~/miniforge3/envs/agno/lib/python3.12/site-packages/agno`
> 更新时间：2026-05-19

---

## 方法签名

```python
await agent.arun(
    input,                          # 必填
    *,
    stream=None,
    user_id=None,
    session_id=None,
    session_state=None,
    run_context=None,
    run_id=None,
    audio=None,
    images=None,
    videos=None,
    files=None,
    stream_events=None,
    knowledge_filters=None,
    add_history_to_context=None,
    add_dependencies_to_context=None,
    add_session_state_to_context=None,
    dependencies=None,
    metadata=None,
    output_schema=None,
    yield_run_output=None,
    debug_mode=None,
    background=False,
) -> RunOutput | AsyncIterator[RunOutputEvent]
```

---

## 一、核心输入

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `input` | `str \| List \| Dict \| Message \| BaseModel \| List[Message]` | **必填** | 本次对话的用户输入。最常用是字符串，也支持结构化消息 |

---

## 二、Session 与用户标识

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `user_id` | `str` | `None` | 覆盖 agent 实例的 `user_id`。标识 session 的归属者，读取记忆时按此查询。**不是"谁发的消息"**，而是"这个 session 属于谁" |
| `session_id` | `str` | `None` | 覆盖 agent 实例的 `session_id`。相同 `session_id` 的多次调用共享对话历史 |
| `session_state` | `Dict` | `None` | 本次 run 携带的临时状态，会注入 run_context，可选持久化到 DB |
| `run_id` | `str` | 自动生成 UUID | 本次 run 的唯一标识，用于 tracing 和日志关联。不传则每次自动生成 |

> **`user_id` 与 `session_id` 最佳实践：**
> - `user_id` 建议固定为 agent 自身 ID（如 `AGENT_ID`），而不是消息发送方 ID
> - 消息发送方信息应放在 `input` 内容里（如 `sender_tag`）
> - `session_id` 按会话边界设计：私聊用 `direct:{from_user}`，群聊用 `group:{group_id}`

---

## 三、多媒体输入

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `images` | `Sequence[Image]` | `None` | 本次输入携带的图片（需模型支持视觉能力） |
| `audio` | `Sequence[Audio]` | `None` | 本次输入携带的音频 |
| `videos` | `Sequence[Video]` | `None` | 本次输入携带的视频 |
| `files` | `Sequence[File]` | `None` | 本次输入携带的文件 |

Sabio 运行时会将图片 Markdown 物化为 `images`，将显式的
`[📎 filename](Sabio附件URL)` 和 `[🎤 语音 N秒](Sabio附件URL)` 按 MIME 分流到
`files`、`audio` 或 `videos`；语音标记会从 URL 恢复真实的 `.opus` 文件名。
框架不支持的类型保留原 Markdown URL，并在输入中追加降级提示。

---

## 四、流式输出

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `stream` | `bool` | `None`（继承 agent 配置） | `True` 时返回 `AsyncIterator`，逐步输出内容；`False` 时等全部完成再返回 `RunOutput` |
| `stream_events` | `bool` | `None`（继承 agent 配置） | 配合 `stream=True`，将每个 RunEvent（LLM token、工具调用开始/结束等）单独推送，而不只是文本 token |
| `yield_run_output` | `bool` | `None` | 流式模式下，是否在最后额外 yield 一个完整的 `RunOutput` 对象 |

---

## 五、上下文控制（覆盖 agent 默认配置）

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `add_history_to_context` | `bool` | `None`（继承 agent 配置） | 是否将历史对话注入 prompt（需 agent 配置了 `db`） |
| `add_session_state_to_context` | `bool` | `None`（继承 agent 配置） | 是否将 `session_state` 注入 system prompt |
| `add_dependencies_to_context` | `bool` | `None`（继承 agent 配置） | 是否将 `dependencies` 注入 system prompt |
| `dependencies` | `Dict` | `None`（继承 agent 配置） | 本次 run 注入的外部依赖对象，覆盖 agent 级别的 `dependencies` |
| `knowledge_filters` | `Dict \| List[FilterExpr]` | `None`（继承 agent 配置） | 本次 run 的知识库检索过滤条件，覆盖 agent 级别的 `knowledge_filters` |

---

## 六、输出格式

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `output_schema` | `Type[BaseModel] \| Dict` | `None`（继承 agent 配置） | 本次 run 的结构化输出 schema，覆盖 agent 级别配置 |
| `metadata` | `Dict` | `None`（继承 agent 配置） | 本次 run 附加的元数据，存入 DB，不影响推理逻辑 |

---

## 七、运行模式

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `background` | `bool` | `False` | `True` 时立即返回，在后台 task 中异步执行。**需要 agent 配置 `db`**，否则抛异常。配合 `stream=True` 可通过队列推送事件 |
| `run_context` | `RunContext` | `None` | 直接传入自定义 `RunContext` 对象，覆盖自动构建的上下文（高级用法） |

---

## 八、调试

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `debug_mode` | `bool` | `None`（继承 agent 配置） | 开启后打印详细推理日志（每步 LLM 调用、工具调用、token 用量）到 stderr，仅影响本次 run |

---

## 返回值

| 场景 | 返回类型 | 说明 |
|------|----------|------|
| `stream=False`（默认） | `RunOutput` | 完整的 run 结果，包含 `content`、`metrics`、`events` 等 |
| `stream=True` | `AsyncIterator[RunOutputEvent]` | 逐步推送的事件流，需用 `async for` 消费 |
| `stream=True, yield_run_output=True` | `AsyncIterator[RunOutputEvent]` | 同上，最后额外 yield 一个 `RunOutput` |
| `background=True` | `RunOutput`（含 `run_id`） | 立即返回，run 在后台执行，通过 `run_id` 轮询结果 |

**`RunOutput` 常用字段：**

```python
response = await agent.arun("你好")

response.content        # str，LLM 回复的文本内容
response.content_type   # 内容类型
response.metrics        # RunMetrics，包含 token 用量、耗时等
response.metrics.input_tokens
response.metrics.output_tokens
response.metrics.time   # 总耗时（秒）
response.run_id         # 本次 run 的唯一 ID
response.session_id     # 本次 session ID
response.events         # List[RunOutputEvent]，所有事件列表
```

---

## 与 `Agent.__init__` 参数的关系

两者有大量同名参数（`user_id`、`session_id`、`stream`、`debug_mode`、`output_schema` 等）。

**优先级规则：`arun()` 参数 > `Agent.__init__` 参数**

- `arun()` 中传入的参数**只影响本次调用**，不修改 agent 实例的配置
- 未在 `arun()` 中传入的参数（值为 `None`），回退到 agent 构造时的配置
- `agent.__init__` 定义"全局默认行为"，`arun()` 做"单次覆盖"

```python
agent = Agent(
    model="anthropic:claude-sonnet-4-6",
    add_history_to_context=True,   # 全局默认：注入历史
    stream=False,                  # 全局默认：不流式
    debug_mode=False,              # 全局默认：不 debug
)

# 本次覆盖：流式 + debug，其余继承全局配置
async for event in await agent.arun("你好", stream=True, debug_mode=True):
    print(event)

# 本次覆盖：不注入历史（节省 token），其余继承全局
response = await agent.arun("今天天气怎么样", add_history_to_context=False)
```

> 详细参数说明请参考：[agno-agent-params.md](./agno-agent-params.md)
