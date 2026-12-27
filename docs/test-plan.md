# agno-agent 测试用例规划

> 状态：待实施（重构前先行补充）  
> 测试框架：`pytest` + `pytest-asyncio`

---

## 原则

- **不依赖外部服务**：所有测试 mock 掉数据库、LLM、TeamChat 连接
- **覆盖核心路径**：重点测试容易出错的边界和关键业务逻辑
- **重构安全网**：测试通过 = 重构后行为未变，不通过 = 重构引入了回归

---

## 目录结构

```
tests/
├── conftest.py               # 公共 fixtures（env mock、agent mock 等）
├── test_config.py            # 配置读取
├── test_builder.py           # _build_model / ensure_database / get_db
├── test_process.py           # process_message 流式推理
├── test_session.py           # session_worker / enqueue_message / record_group_message
├── test_learning.py          # enqueue_learning / _learning_consumer
├── test_trim.py              # _trim_session_runs_task SQL 逻辑
└── test_otel.py              # _patch_otel_unicode
```

---

## `conftest.py`

```python
import os, pytest

@pytest.fixture(autouse=True)
def mock_env(monkeypatch):
    """为所有测试注入最小可用环境变量，避免 import 时 _require_env 报错。"""
    envs = {
        "AGNO_TEAMCHAT_SERVER_URL": "http://localhost:3000",
        "AGNO_TEAMCHAT_TOKEN":      "test-token",
        "AGNO_TEAMCHAT_AGENT_ID":   "agent-test",
        "AGNO_TEAMCHAT_AGENT_NAME": "TestAgent",
        "AGNO_API_KEY":             "test-api-key",
        "AGNO_MODEL":               "openai:gpt-4o",
        "AGNO_DB_HOST":             "localhost",
        "AGNO_DB_PORT":             "5432",
        "AGNO_DB_USER":             "test",
        "AGNO_DB_PASSWORD":         "test",
    }
    for k, v in envs.items():
        monkeypatch.setenv(k, v)
```

---

## `test_config.py` — 配置读取

| 用例 ID | 描述 | 预期 |
|---------|------|------|
| `test_require_env_present` | 环境变量存在时正常返回 | 返回对应值 |
| `test_require_env_missing` | 环境变量缺失时 raise | 抛出 `RuntimeError`，消息含变量名 |
| `test_require_env_empty_string` | 环境变量为空字符串时 raise | 抛出 `RuntimeError` |
| `test_db_url_format` | `DB_URL` 拼接格式正确 | `postgresql://user:pass@host:port/agent_id` |
| `test_learning_defaults` | `AGNO_LEARNING_*` 未设置时 fallback 到主模型 | `LEARNING_API_KEY == API_KEY`，`LEARNING_MODEL == MODEL` |
| `test_learning_enabled_values` | `LEARNING_ENABLED` 识别 `1/true/yes`（大小写） | 对应为 `True` |
| `test_learning_disabled_values` | `LEARNING_ENABLED` 其他值为 `False` | `False` |

---

## `test_builder.py` — Agent 构建

| 用例 ID | 描述 | 预期 |
|---------|------|------|
| `test_build_model_with_colon` | `openai:gpt-4o` 返回 OpenAIChat 实例 | `isinstance(result, OpenAIChat)` |
| `test_build_model_without_colon` | `gpt-4o`（无冒号）直接返回字符串 | `result == "gpt-4o"` |
| `test_build_model_unknown_provider` | `unknown:model` 返回原始字符串（不抛异常） | `result == "unknown:model"` |
| `test_build_model_import_error` | provider 依赖未安装时降级返回字符串 | `result == "xxx:model"`，无异常 |
| `test_build_model_all_providers` | 遍历所有已知 provider，import 成功时返回正确类型 | 各自对应类型 |
| `test_get_agent_before_init` | 未 init 时调用 `get_agent()` | 抛出 `RuntimeError` |
| `test_ensure_database_creates` | 目标 DB 不存在时执行 CREATE | mock sqlalchemy，验证 SQL 被调用 |
| `test_ensure_database_exists` | 目标 DB 已存在时跳过 CREATE | mock sqlalchemy，验证 CREATE 未调用 |

---

## `test_process.py` — 消息推理流程

> 需 mock：`get_agent()`、`TeamchatClient`、`_send_stream_event`、`agent.arun()`

| 用例 ID | 描述 | 预期 |
|---------|------|------|
| `test_process_message_direct` | 私聊消息正常推理并发送 marker | `reply_to == msg.from_user`，收到 RUN_STARTED + RUN_COMPLETED marker |
| `test_process_message_group` | 群聊消息正常推理并发送 marker | `reply_to == msg.to` |
| `test_process_message_typing_sent` | 推理前后发送 typing start/stop | `send_typing` 被调用两次（start/stop） |
| `test_process_message_exception` | `agent.arun()` 抛异常 | 发送错误提示消息，typing stop 仍被发送 |
| `test_process_message_run_cancelled` | 推理被 cancel | `CancelledError` 向上传播，typing stop 被发送（finally 保护） |
| `test_buffer_stream_merges_content_delta` | 连续 CONTENT_DELTA 被合并 | 两个 delta 合并为一个，只发一次 marker |
| `test_buffer_stream_flush_on_type_change` | 类型切换时触发 flush | 先 flush 上一条，再 buffer 新类型 |
| `test_send_stream_event_format` | marker 格式正确 | 内容以 `__META:STREAM_EVENT:1\n` 开头，JSON 可解析 |
| `test_typing_heartbeat_stops_on_event` | stop_event 触发后心跳退出 | 设置 stop_event 后，循环在当前等待完成后退出 |
| `test_typing_heartbeat_resends` | 8s 内未停止则重发 start | mock timeout=0.1s，验证 `send_typing` 被多次调用 |

---

## `test_session.py` — Session 串行化

> 需 mock：`process_message`、`record_group_message`、`TeamchatClient`

| 用例 ID | 描述 | 预期 |
|---------|------|------|
| `test_enqueue_message_creates_worker` | 首条消息时创建 queue + worker task | `_session_tasks` 中有对应 task |
| `test_enqueue_message_reuses_queue` | 同 session 第二条消息复用队列 | queue 中有 2 条消息 |
| `test_session_worker_serial` | 同 session 两条消息串行处理 | msg2 等 msg1 处理完后才开始 |
| `test_session_worker_concurrent_sessions` | 不同 session 并发处理 | 两 session worker 同时运行 |
| `test_session_worker_cancel_mid_process` | worker 被 cancel 后重建 | cancel 后 `_restart_worker_if_needed` 被调用 |
| `test_record_group_message_text` | 普通文本消息写入 session | `_upsert_run_to_session` 被调用 |
| `test_record_group_message_content_delta` | `event_type=content_delta` 的 marker 写入 session | 同上 |
| `test_record_group_message_skip_tool_call` | 工具调用类 marker 不写入 session | `_upsert_run_to_session` 未被调用 |
| `test_record_group_message_skip_run_started` | `run_started` marker 不写入 | 同上 |
| `test_is_text_message_plain` | 普通文本返回 `True` | `True` |
| `test_is_text_message_content_delta` | content_delta marker 返回 `True` | `True` |
| `test_is_text_message_tool_call` | tool_call_started marker 返回 `False` | `False` |
| `test_is_text_message_invalid_json` | 格式错误 marker 返回 `False`（保守跳过） | `False` |
| `test_restart_worker_with_pending` | 队列有消息时重建 worker | 新 task 被创建 |
| `test_restart_worker_empty_queue` | 队列空时清除 session 状态 | `_session_queues` 中无该 session |

---

## `test_learning.py` — Learning 异步队列

> 需 mock：`LearningMachine.aprocess`

| 用例 ID | 描述 | 预期 |
|---------|------|------|
| `test_enqueue_learning_disabled` | `LEARNING_ENABLED=False` 时入队无效 | 队列仍为空 |
| `test_enqueue_learning_no_machine` | `_learning_machine=None` 时入队无效 | 队列仍为空 |
| `test_enqueue_learning_normal` | 正常入队 | 队列 qsize=1，payload 字段正确 |
| `test_learning_consumer_calls_aprocess` | consumer 取出任务后调用 `aprocess` | mock 验证调用参数正确 |
| `test_learning_consumer_empty_messages` | messages 为空时跳过 `aprocess` | `aprocess` 未被调用 |
| `test_learning_consumer_aprocess_exception` | `aprocess` 抛异常时消费者不退出 | consumer 继续运行，无 crash |
| `test_learning_consumer_cancel` | consumer 被 cancel 时干净退出 | 无异常抛出，task 标记为 done |
| `test_build_learning_machine_disabled` | `LEARNING_ENABLED=False` 返回 `None` | `None` |
| `test_build_learning_machine_enabled` | `LEARNING_ENABLED=True` 返回 LearningMachine | `isinstance(result, LearningMachine)` |

---

## `test_trim.py` — Session runs 裁剪

> 需 mock：`sqlalchemy create_engine`

| 用例 ID | 描述 | 预期 |
|---------|------|------|
| `test_trim_runs_sql_called` | 正常情况下 SQL UPDATE 被执行 | mock engine 中 execute 被调用 |
| `test_trim_runs_logs_affected` | `rowcount > 0` 时打印日志 | log 消息含裁剪行数 |
| `test_trim_runs_no_log_when_zero` | `rowcount == 0` 时不打印 | log 无 trim_runs 消息 |
| `test_trim_runs_exception_does_not_crash` | SQL 抛异常时任务不崩溃，继续下一轮 | 无异常传播出 `_trim_session_runs_task` |
| `test_trim_runs_interval` | 每次 trim 后等待 `_RUNS_TRIM_INTERVAL` 秒 | mock sleep，验证调用间隔 |

---

## `test_otel.py` — OTEL unicode 补丁

| 用例 ID | 描述 | 预期 |
|---------|------|------|
| `test_patch_otel_no_provider` | provider 不支持 `add_span_processor` 时不抛异常 | 无异常，打印 warning |
| `test_unicode_decode_processor_plain_chinese` | 普通中文（无 `\u` 转义）不被修改 | 原值不变 |
| `test_unicode_decode_processor_escaped` | `\uXXXX` 转义字符串被还原 | `\u4e2d\u6587` → `中文` |
| `test_unicode_decode_processor_json_array` | JSON 数组类型属性被正确处理 | `ensure_ascii=False` 序列化后中文可见 |
| `test_unicode_decode_processor_other_keys` | 非目标 key 不被处理 | 其他 key 值不变 |
| `test_unicode_decode_processor_no_attributes` | `span.attributes` 为 `None` 时不报错 | 无异常 |

---

## 覆盖率目标

| 模块 | 目标覆盖率 |
|------|-----------|
| `config.py` | ≥ 90% |
| `agent/builder.py` | ≥ 80% |
| `agent/process.py` | ≥ 75% |
| `agent/session.py` | ≥ 85% |
| `agent/learning.py` | ≥ 85% |
| `agent/trim.py` | ≥ 80% |
| `agent/otel.py` | ≥ 90% |

---

## 依赖安装

```bash
pip install pytest pytest-asyncio pytest-mock
```

`pyproject.toml` 中添加：

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```