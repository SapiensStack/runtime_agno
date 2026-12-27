# Agno `Agent` 构造函数参数说明

> 基于 agno SDK 源码 + 官方文档（https://docs.agno.com/reference/agents/agent）整理
> 更新时间：2026-05-19

---

## 一、模型配置

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `model` | `Model \| str` | `None` | 使用的 LLM 模型，如 `anthropic:claude-sonnet-4-6`。支持 Model 对象或 `provider:model_id` 字符串 |
| `fallback_config` | `FallbackConfig` | `None` | 主模型失败时的降级策略配置（优先于 `fallback_models`） |
| `fallback_models` | `List[Model \| str]` | `None` | 主模型失败时按顺序尝试的备用模型列表 |

---

## 二、身份与标识

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `name` | `str` | `None` | Agent 的名称，用于日志和 system prompt 展示 |
| `id` | `str` | `None` | Agent 自身的唯一 ID，标识"这个 Agent 是谁"。不传则每次启动自动生成新 UUID |
| `role` | `str` | `None` | Agent 的角色描述，注入 system prompt 的 `<your_role>` 标签 |
| `description` | `str` | `None` | Agent 的描述，作为 system prompt 的第一段 |
| `instructions` | `str \| List[str] \| Callable` | `None` | Agent 的行为指令，追加在 description 后面 |

> ⚠️ **`id` 与 `user_id` 的区别：**
>
> | | `id` | `user_id` |
> |--|------|-----------|
> | **含义** | Agent 自身的标识（"这个 Agent 是谁"） | Session 的归属者（"谁在使用这个 Agent"） |
> | **作用** | 在 DB 中区分不同的 agent 实体（对应 `agno_sessions.agent_id`） | 隔离不同用户的 session 和记忆（对应 `agno_sessions.user_id`、`agno_memories.user_id`） |
> | **关系** | 同一个 `id` 的 Agent 可服务多个不同 `user_id` | 同一个 `user_id` 可在不同 `session_id` 下与 Agent 交互 |
> | **两者是否需要一致** | **不需要**，完全独立的两个维度 | — |
> | **建议** | **务必固定写死**，否则每次重启生成新 UUID，历史 session 全部断链 | 按业务语义传入，如 agent 自身 ID、用户 ID 等 |
>
> ```python
> # 示例：同一个 researcher agent 服务不同用户
> Agent(id="researcher")   # agent 实体固定
> # 不同用户各自的 session 独立
> agent.arun("...", user_id="yangxu",  session_id="direct:yangxu")
> agent.arun("...", user_id="main",    session_id="direct:main")
> agent.arun("...", user_id="researcher", session_id="group:teamchat-dev")
> ```

---

## 三、Session 与用户

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `user_id` | `str` | `None` | Session 所属用户 ID。作为 session 存储的归属标识，读取记忆时按此查询 |
| `session_id` | `str` | `None` | 会话 ID。相同 `session_id` 的多次 `arun` 共享对话历史。不传则自动生成并 sticky 到 agent 实例 |
| `session_state` | `Dict` | `None` | 本 session 的额外状态数据，可在推理中读取，会持久化到 DB |
| `add_session_state_to_context` | `bool` | `False` | 是否将 `session_state` 注入 system prompt |
| `overwrite_db_session_state` | `bool` | `False` | 每次 run 时是否用当前 `session_state` 覆盖 DB 中存储的状态 |
| `enable_agentic_state` | `bool` | `False` | 开启 agentic state 能力（agent 可主动读写 session state） |
| `cache_session` | `bool` | `False` | 是否在内存中缓存 session 对象，减少 DB 读取 |

---

## 四、历史对话

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `add_history_to_context` | `bool` | `False` | 是否将历史对话注入 prompt（需配置 `db`） |
| `num_history_runs` | `int` | `None` | 注入最近 N 次 run 的历史（与 `num_history_messages` 互斥）。两者都不设时，内部兜底为 3 |
| `num_history_messages` | `int` | `None` | 注入最近 N 条消息的历史（与 `num_history_runs` 互斥） |
| `max_tool_calls_from_history` | `int` | `None` | 从历史中最多注入多少条工具调用记录。不设则全部保留 |
| `store_history_messages` | `bool` | `False` | 是否把历史消息也存入 DB |
| `search_past_sessions` | `bool` | `False` | 是否跨 session 搜索历史（即旧参数 `search_session_history`） |
| `num_past_sessions_to_search` | `int` | `None` | 跨 session 搜索时最多搜索多少个历史 session，建议设 2~3（即旧参数 `num_history_sessions`） |
| `num_past_session_runs_in_search` | `int` | `None` | 每个历史 session 中最多取多少条 run |

> 注：`search_past_sessions` / `num_past_sessions_to_search` 是新参数名，旧名 `search_session_history` / `num_history_sessions` 仍可用，内部自动映射。

---

## 五、记忆系统

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `db` | `BaseDb \| AsyncBaseDb` | `None` | 持久化存储，支持 SQLite / Postgres。session、记忆、traces 都存这里 |
| `enable_agentic_memory` | `bool` | `False` | 给 agent 添加 `update_user_memory` 工具，让其能主动写记忆 |
| `update_memory_on_run` | `bool` | `False` | 每次 run 结束后自动提取并更新记忆（无需 agent 主动调工具） |
| `add_memories_to_context` | `bool` | `None` | 将已存储的记忆读出来注入 system prompt。默认 `None`（不注入），需显式设为 `True` 才生效 |
| `memory_manager` | `MemoryManager` | `None` | 自定义记忆管理器，不传则使用默认实现 |
| `enable_session_summaries` | `bool` | `False` | 开启 session 摘要功能（长对话自动压缩） |
| `add_session_summary_to_context` | `bool` | `None` | 是否将 session 摘要注入 system prompt |
| `session_summary_manager` | `SessionSummaryManager` | `None` | 自定义摘要管理器 |

> ⚠️ **`enable_agentic_memory` vs `add_memories_to_context` 区别：**
> - `enable_agentic_memory`：**写能力**，给 agent 一个工具让它能把信息存入 DB
> - `add_memories_to_context`：**读能力**，每次推理时把 DB 里的记忆注入 system prompt
> - 两者**完全独立**，需要同时开启才能实现"写入并在下次推理中生效"

---

## 六、工具与技能

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `tools` | `List[Toolkit \| Callable \| Function \| Dict]` | `None` | 赋予 agent 的工具列表 |
| `tool_call_limit` | `int` | `None` | 单次 run 最多调用工具的次数上限 |
| `tool_choice` | `str \| Dict` | `None` | 强制指定工具选择策略（如 `"auto"` / `"required"` / 指定工具名） |
| `tool_hooks` | `List[Callable]` | `None` | 工具调用前后运行的钩子函数 |
| `skills` | `Skills` | `None` | 赋予 agent 的技能集合 |
| `compress_tool_results` | `bool` | `False` | 是否压缩工具调用结果（节省 context 空间） |
| `compression_manager` | `CompressionManager` | `None` | 自定义压缩管理器 |
| `store_tool_messages` | `bool` | `True` | 是否将工具调用结果存入 DB |
| `store_media` | `bool` | `True` | 是否将多媒体内容存入 DB |

---

## 七、知识库

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `knowledge` | `KnowledgeProtocol` | `None` | 外挂知识库（支持向量检索） |
| `knowledge_filters` | `Dict \| List[FilterExpr]` | `None` | 知识库检索时的默认过滤条件 |
| `enable_agentic_knowledge_filters` | `bool` | `None` | 允许 agent 自主决定知识库过滤条件 |
| `add_knowledge_to_context` | `bool` | `False` | 通过 RAG 将知识库引用直接注入用户 prompt |
| `knowledge_retriever` | `Callable` | `None` | 自定义知识检索函数，返回引用内容加入用户消息 |
| `search_knowledge` | `bool` | `True` | 是否给 agent 添加知识库搜索工具 |
| `add_search_knowledge_instructions` | `bool` | `True` | 是否在 system prompt 中添加知识库搜索指引 |
| `update_knowledge` | `bool` | `False` | 是否给 agent 添加知识库更新工具 |
| `references_format` | `"json" \| "yaml"` | `"json"` | 知识库引用的输出格式 |

---

## 八、System Prompt 构建

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `system_message` | `str \| Callable \| Message` | `None` | 完全自定义 system prompt，设置后忽略其他构建逻辑 |
| `system_message_role` | `str` | `"system"` | system 消息的角色标识 |
| `build_context` | `bool` | `True` | 是否自动构建 system prompt（`False` 则跳过） |
| `introduction` | `str` | `None` | agent 的自我介绍消息，新 session 开始时作为第一条消息发出 |
| `use_instruction_tags` | `bool` | `False` | 是否用 `<instructions>` XML 标签包裹指令（源码默认 `False`；官方文档写的是 `True`，以源码为准） |
| `expected_output` | `str` | `None` | 期望的输出格式描述，注入 `<expected_output>` 标签 |
| `additional_context` | `str` | `None` | 附加的背景信息，追加在 system prompt 末尾 |
| `markdown` | `bool` | `False` | 是否在 system prompt 中要求 markdown 格式输出 |
| `add_name_to_context` | `bool` | `False` | 是否将 agent name 注入 system prompt |
| `add_datetime_to_context` | `bool` | `False` | 是否将当前时间注入 system prompt |
| `add_location_to_context` | `bool` | `False` | 是否将当前地理位置注入 system prompt |
| `datetime_format` | `str` | `None` | 时间格式，如 `"%Y-%m-%d %H:%M"` |
| `timezone_identifier` | `str` | `None` | 时区，遵循 TZ Database 格式，如 `"Asia/Shanghai"` |
| `resolve_in_context` | `bool` | `True` | 是否解析 system prompt 中的 session_state / dependencies / metadata 占位符 |

---

## 九、Hooks 与推理链

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `pre_hooks` | `List[Callable \| BaseGuardrail \| BaseEval]` | `None` | agent-session 加载后、处理开始前执行的钩子 |
| `post_hooks` | `List[Callable \| BaseGuardrail \| BaseEval]` | `None` | 输出生成后、返回前执行的钩子 |
| `reasoning` | `bool` | `False` | 开启多步推理链（CoT），逐步思考后再给出答案 |
| `reasoning_model` | `Model \| str` | `None` | 用于推理链的专用模型（不传则复用主模型） |
| `reasoning_agent` | `Agent` | `None` | 用于推理链的专用 agent |
| `reasoning_min_steps` | `int` | `1` | 推理链最少步数 |
| `reasoning_max_steps` | `int` | `10` | 推理链最多步数 |
| `read_chat_history` | `bool` | `False` | 是否给 agent 添加读取聊天历史的工具 |
| `read_tool_call_history` | `bool` | `False` | 是否给 agent 添加读取工具调用历史的工具 |

---

## 十、重试策略

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `retries` | `int` | `0` | run 失败时的重试次数 |
| `delay_between_retries` | `int` | `1` | 重试间隔（秒） |
| `exponential_backoff` | `bool` | `False` | 是否使用指数退避策略（每次重试间隔翻倍） |

---

## 十一、输出控制

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `output_schema` | `Type[BaseModel] \| Dict` | `None` | 指定结构化输出的 schema（Pydantic model 或 JSON schema） |
| `input_schema` | `Type[BaseModel]` | `None` | 验证输入格式的 schema |
| `parse_response` | `bool` | `True` | 是否自动将 LLM 返回值转换为 `output_schema` 格式 |
| `parser_model` | `Model \| str` | `None` | 用于解析主模型输出的专用二级模型 |
| `parser_model_prompt` | `str` | `None` | 解析模型的额外提示 |
| `output_model` | `Model \| str` | `None` | 用于生成结构化输出的专用模型 |
| `output_model_prompt` | `str` | `None` | 输出模型的额外提示 |
| `structured_outputs` | `bool` | `None` | 是否使用模型原生的结构化输出能力（如 OpenAI structured outputs） |
| `use_json_mode` | `bool` | `False` | 设置了 `output_schema` 时，强制模型返回 JSON 对象而非 Pydantic model |
| `save_response_to_file` | `str` | `None` | 将 run 结果保存到文件的路径 |
| `send_media_to_model` | `bool` | `True` | `False` 时，多媒体内容仅供工具使用，不发送给 LLM |

---

## 十二、流式输出

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `stream` | `bool` | `None` | 是否开启流式输出（`arun` 返回 `AsyncIterator`） |
| `stream_events` | `bool` | `False` | 是否流式推送中间步骤事件（LLM token、工具调用等） |
| `store_events` | `bool` | `False` | 是否将 events 持久化到 `RunOutput` |
| `events_to_skip` | `List[RunEvent]` | `None`（默认跳过 `run_content`） | 指定哪些 event 类型不存储到 RunOutput |

---

## 十三、跟进问题（Followups）

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `followups` | `bool` | `False` | run 结束后自动生成跟进问题 |
| `num_followups` | `int` | `3` | 生成跟进问题的数量 |
| `followup_model` | `Model \| str` | `None` | 用于生成跟进问题的专用模型 |

---

## 十四、依赖注入

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `dependencies` | `Dict` | `None` | 注入给工具和 prompt 函数的外部依赖对象 |
| `add_dependencies_to_context` | `bool` | `False` | 是否将 dependencies 注入用户 prompt |
| `additional_input` | `List[str \| Dict \| BaseModel \| Message]` | `None` | 追加在 system message 之后、用户消息之前的额外消息列表 |
| `user_message_role` | `str` | `"user"` | 用户消息的角色标识 |
| `build_user_context` | `bool` | `True` | 是否自动构建用户消息上下文（`False` 则跳过） |

---

## 十五、学习与文化知识

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `learning` | `bool \| LearningMachine` | `None` | 开启 learning 能力（从交互中学习并积累） |
| `add_learnings_to_context` | `bool` | `True` | 是否将已学习内容注入 system prompt |
| `culture_manager` | `CultureManager` | `None` | 自定义文化知识管理器 |
| `enable_agentic_culture` | `bool` | `False` | 允许 agent 主动贡献文化知识 |
| `update_cultural_knowledge` | `bool` | `False` | 每次 run 后自动更新文化知识 |
| `add_culture_to_context` | `bool` | `None` | 是否将文化知识注入 system prompt |

---

## 十六、调试与监控

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `debug_mode` | `bool` | `False` | 开启 debug 日志，输出每步推理、工具调用、token 用量到 stderr |
| `debug_level` | `1 \| 2` | `1` | debug 详细程度，`2` 输出更多内部信息 |
| `telemetry` | `bool` | `True` | 是否向 `os-api.agno.com` 发送最小化匿名遥测数据 |
| `metadata` | `Dict` | `None` | 附加到 agent/run 的元数据，存入 DB，不影响推理 |

---

## 十七、缓存

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `cache_callables` | `bool` | `True` | 是否缓存 callable 类型的工具/知识检索结果 |
| `callable_tools_cache_key` | `Callable` | `None` | 自定义工具缓存 key 生成函数 |
| `callable_knowledge_cache_key` | `Callable` | `None` | 自定义知识缓存 key 生成函数 |

---

## 附：与 `arun()` 的对比

`Agent.__init__` 定义 agent 的**静态配置**（身份、能力、全局策略），`arun()` 控制**单次运行行为**。

重叠参数（`user_id`、`session_id`、`stream`、`debug_mode`、`output_schema` 等）在 `arun()` 中传入时**优先级更高**，仅影响本次调用，不修改 agent 实例的默认配置。

> 详细参数说明请参考：[agno-arun-params.md](./agno-arun-params.md)
