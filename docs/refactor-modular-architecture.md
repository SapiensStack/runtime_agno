# agno-agent 模块化重构方案

> 状态：待实施  
> 优先级：测试用例先行，重构次之

---

## 背景

当前 `agno_agent.py` 单文件 **1128 行**，包含 6 个关注点：配置读取、Agent 构建、消息处理、Session 串行化、Learning 异步队列、DB 维护、OTEL 修复。  
随着功能持续增加，阅读和维护成本线性上升，需要按分层架构拆分为独立模块。

---

## 目标目录结构

```
agno-agent/
├── agno_agent.py          # 入口：run() + if __name__，≤50 行
├── config.py              # 环境变量读取 + 配置常量
└── agent/                 # 核心业务包
    ├── __init__.py
    ├── builder.py         # Agent 生命周期管理
    ├── session.py         # Session 串行化消息处理
    ├── process.py         # 单条消息推理 + 流式发送
    ├── learning.py        # 异步 Learning 队列
    ├── trim.py            # Session runs 定时裁剪
    └── otel.py            # OTEL unicode 补丁
```

---

## 模块职责说明

### `config.py` — 纯配置，无业务逻辑

| 内容 | 说明 |
|------|------|
| `_require_env(key)` | 环境变量读取，缺失直接 raise |
| `SERVER_URL / API_TOKEN / AGENT_ID / AGENT_NAME` | TeamChat 连接参数 |
| `DB_URL / AGNO_DB_*` | 数据库连接参数 |
| `API_KEY / MODEL` | 主模型参数 |
| `LEARNING_API_KEY / LEARNING_MODEL / LEARNING_ENABLED` | Learning 模型参数 |
| `DEBUG_MODE / TC_IMAGE_NAME / TC_IMAGE_TAG` | 运行时环境参数 |
| `_RUNS_TRIM_KEEP / _RUNS_TRIM_INTERVAL` | DB 裁剪参数（从 trim.py 上移） |

### `agent/builder.py` — Agent 生命周期

| 内容 | 说明 |
|------|------|
| `_build_model(model_str, api_key)` | 从 `provider:model_id` 字符串构建 agno Model 实例 |
| `_build_skills(runtime_config)` | 加载 LocalSkills，汇总 Skills 对象 |
| `ensure_database(db_url)` | 创建数据库（若不存在） |
| `get_db()` | PostgresDb 单例 |
| `init_agent(runtime_config)` | 根据运行时配置创建 Agent 单例 |
| `get_agent()` | 返回 Agent 单例（未初始化则 raise） |
| `_db / _agent / _agent_base_additional_context` | 模块级单例变量 |

### `agent/process.py` — 单条消息推理

| 内容 | 说明 |
|------|------|
| `StreamEventType` | 流式 marker 协议枚举 |
| `typing_heartbeat(...)` | Typing 心跳协程，每 8s 重发 start |
| `_send_stream_event(...)` | 发送流式 marker（走 send_message） |
| `_send_reasoning_stream(...)` | 发送推理思考流（走 send_stream_event） |
| `process_message(client, msg)` | 完整推理流程：注入 context → arun 流式 → flush |

内部辅助（闭包内）：`_flush_stream / _buffer_stream / _send_reasoning_delta`

### `agent/session.py` — Session 串行化

| 内容 | 说明 |
|------|------|
| `_session_queues / _session_tasks / _active_run_ids` | 模块级状态字典 |
| `_STREAM_EVENT_PREFIX` | 流式事件前缀常量 |
| `_is_text_message(content)` | 判断是否为文本类消息 |
| `_upsert_run_to_session(...)` | 读 session → upsert_run → 写回 DB |
| `record_group_message(msg)` | 群聊消息静默写入 session 历史 |
| `_restart_worker_if_needed(...)` | 队列非空时重建 worker |
| `session_worker(session_id, q, client)` | 每 session 独立消费者 |
| `enqueue_message(msg, client)` | 消息入队，按需创建 worker |

### `agent/learning.py` — 异步 Learning 队列

| 内容 | 说明 |
|------|------|
| `_learning_machine / _learning_queue` | 模块级单例 |
| `_build_learning_machine()` | 构建 LearningMachine（仅 LEARNING_ENABLED 时） |
| `_learning_consumer()` | 串行消费队列，调 LearningMachine.aprocess |
| `enqueue_learning(messages, user_id, session_id)` | 非阻塞投队列 |

### `agent/trim.py` — Session runs 裁剪

| 内容 | 说明 |
|------|------|
| `_trim_session_runs_task()` | 后台定时任务，裁剪过长的 runs JSONB |

### `agent/otel.py` — OTEL 补丁

| 内容 | 说明 |
|------|------|
| `_patch_otel_unicode()` | 注入 SpanProcessor，修复中文 unicode 转义 |

### `agno_agent.py` — 纯入口

保留 `run()` 主函数（初始化顺序编排）和 `if __name__` 入口，**≤50 行**。

---

## 依赖关系（单向，无循环）

```
agno_agent.py
    ├── config.py
    ├── agent/builder.py      ← config.py
    ├── agent/session.py      ← config.py, agent/process.py, agent/builder.py
    ├── agent/process.py      ← config.py, agent/builder.py, agent/learning.py
    ├── agent/learning.py     ← config.py, agent/builder.py
    ├── agent/trim.py         ← config.py
    └── agent/otel.py         （无内部依赖）
```

---

## 实施顺序（逐步拆分，每步可独立验证）

| 步骤 | 操作 | 验证方式 |
|------|------|---------|
| 0 | 补充测试用例（**先行**） | 见 `docs/test-plan.md` |
| 1 | 拆出 `config.py` | import 后 `python -c "import config"` 无报错 |
| 2 | 拆出 `agent/otel.py` | 同上 |
| 3 | 拆出 `agent/builder.py` | 同上，需 mock 数据库 |
| 4 | 拆出 `agent/learning.py` | 同上 |
| 5 | 拆出 `agent/trim.py` | 同上 |
| 6 | 拆出 `agent/process.py` | 运行 process 相关单元测试 |
| 7 | 拆出 `agent/session.py` | 运行 session 相关单元测试 |
| 8 | 精简 `agno_agent.py` 为纯入口 | 启动并发一条消息验证全链路 |

---

## 注意事项

1. **模块级副作用**：`config.py` 顶层会调用 `_require_env`，import 时即读环境变量，测试时需提前 mock `os.environ`。
2. **单例变量**：`_db / _agent / _learning_machine / _session_queues` 等模块级变量，重构后用模块作为命名空间即可，无需改成 class。
3. **`make_reply_hook`**：当前未被调用（流式模式下已弃用），重构时移入 `agent/process.py` 存档，可按需删除。
4. **循环导入风险**：`session.py` 依赖 `process.py`，`process.py` 依赖 `session.py` 中的 `_active_run_ids`——需确认后者是否需要跨模块共享。若有循环，将 `_active_run_ids` 提到 `session.py` 并在 `process.py` 中 import。