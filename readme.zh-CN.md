[English](https://github.com/SapiensStack/runtime_agno/blob/main/readme.md) · **简体中文**

# Agno Agent 社区版

## 快速开始

使用发布的镜像即可，无需下载 SDK 或构建源码。

1. 在 Sabio 管理后台将发布的镜像地址和版本标签填入 `agent.runtime.image`。
2. 参考 `.env.example` 设置 `agent.runtime.env`，配置模型和 Agent 身份信息。数据库复用 Teamchat 部署的 PostgreSQL 18，同一命名空间下地址为 `agno-pgvector:5432`，账号需有建库权限。
3. 在 Sabio 中创建并启动 Agno Agent。

## 环境依赖

Python >= 3.12。本版使用 Agno 3.3.7、MCP 2.4.1 和 FastMCP 4.2.11，仅面向新部署。为每个成员使用独立空库，不要直接连接 Agno 2.x 库。Sabio 的 runtime_version 应为空（首次登记）或 3.3.7。镜像标签见 pyproject.toml。

启动时按实际传输协议连接 MCP，握手失败将阻止登录。CodingTools 未指定函数时使用框架默认权限，运行 Shell 需显式开启。默认关闭定时裁剪。设置 AGNO_RUNS_TRIM_ENABLED=true 后，启动时及之后每 600 秒物理删除每个非活跃会话最近 30 条以外的运行记录。可通过 AGNO_RUNS_TRIM_KEEP 和 AGNO_RUNS_TRIM_INTERVAL 调整。/clear 只清空当前会话历史和用量缓存，保留长期记忆。

容器镜像内已预装 Node.js、Playwright Chrome、Midscene CLI/SDK，可直接使用
`midscene`、`midscene-web`、`midscene-test` 进行视觉自动化和 E2E 测试。Midscene
运行时需按所选模型注入官方推荐的 `MIDSCENE_MODEL_API_KEY`、
`MIDSCENE_MODEL_BASE_URL`、`MIDSCENE_MODEL_NAME`、`MIDSCENE_MODEL_FAMILY`。
高级参数、专用 Insight / Planning 模型和调试变量可通过环境变量配置。

## 工具结果和上下文

默认保留最近 5 轮对话，关闭卸载和压缩。开发类 Agent 可在 `agent.runtime.env` 设置 `AGNO_OFFLOAD_TOOL_RESULTS=true`，重新启动后生效。

- 超过 `AGNO_OFFLOAD_THRESHOLD_CHARS`（默认 16000 字符）的适用工具结果由 Agno 写入同一 PostgreSQL 的 AgentFS。数据库账号需要建表和创建 schema 的权限。模型通过 read_result、search_result 回读。单条超过 8000000 字节或会话配额耗尽时可能仅有截断提示。单独裁剪 Run 不会清理正文。
- `AGNO_MAX_TOOL_CALLS_FROM_HISTORY` 未设置时，开启卸载保留最近 2 次工具调用，关闭卸载保留 0 次。原有显式值优先，包括 0。要让近期引用进入下一轮，请移除旧的显式 0 或改为正数。窗口外的引用不会自动找回。
- `AGNO_COMPACTION_ENABLED=true` 默认仅在模型报告上下文超限时尝试压缩。再设置正整数 `AGNO_COMPACTION_AT_TOKENS` 可启用主动压缩，此时由 SDK 管理历史窗口，`AGNO_NUM_HISTORY_RUNS` 不再是硬上限。阈值按本地估算，摘要会增加模型调用并保留原始记录。仅设置阈值不会开启压缩。

## 模型配置

`AGNO_MODEL` 使用 `provider:model_id` 格式。自建 OpenAI-compatible LLM 服务使用：

```bash
AGNO_MODEL=custom:qwen3-coder
AGNO_LLM_BASE_URL=https://your-llm.example.com/v1
AGNO_API_KEY=your-api-key
```

`custom:` provider 会通过 Agno 的 `OpenAILike` 初始化模型，`AGNO_LLM_BASE_URL` 为必填。

如果 Chat Completions 接口提示 function tools 与默认推理强度不兼容，可显式关闭推理：

```bash
AGNO_LLM_REASONING_EFFORT=none
```

该变量不配置时不会向 OpenAI-compatible 服务发送 `reasoning_effort`。

## 上下文 Usage

运行时会在 `RunCompletedEvent` 到达时，按 Sabio 会话缓存 Agno 最新一轮的 token usage，
并通过 Sabio `run_completed` stream meta 的 `usage` 字段上报聊天侧。调用方也可以直接读取
内存快照，或从 Agno 持久化会话刷新：

```python
from agent.usage import get_cached_session_usage, fetch_session_usage

cached_usage = get_cached_session_usage(session_id)
latest_usage = await fetch_session_usage(agent, session_id, user_id)
```

快照包含 `inputTokens`、`outputTokens`、`totalTokens`、缓存 token、推理 token 和成本。
Agno 当前不提供模型上下文窗口上限；`contextWindowUsedTokens` 使用本轮
`RunMetrics.total_tokens` 估算，并通过 `contextWindowUsedTokensEstimated=true` 明确标记，
不能直接视为 精确上下文窗口占用。

## 未读消息追赶

`catch_up_unread` 当前仍在优化，默认关闭。确认需要时可显式开启并调整处理范围：

```bash
AGNO_CATCH_UP_UNREAD_ENABLED=true
AGNO_CATCH_UP_UNREAD_MAX_AGE_MS=3600000
AGNO_CATCH_UP_UNREAD_MAX_PER_SESSION=100
AGNO_CATCH_UP_UNREAD_CONCURRENCY=2
```

## 日志配置

agno-agent 自身和 Python TeamChat SDK 日志可通过 `AGNO_LOG_LEVEL` 控制：

```bash
# 屏蔽 INFO 日志，包括 [ws recv] 等 SDK 收包日志
AGNO_LOG_LEVEL=WARNING
```

## 维护者构建镜像

镜像按 `requirements.txt` 从 PyPI 安装 `sabio-client-sdk` 等依赖。

镜像保留 `.deps/root/` → `/root/` 的复制机制。默认仅允许占位文件、`.bashrc` 和 `.local/bin/`；新增公开文件时在 `.dockerignore` 里显式放行。不要将密钥、凭据或带认证信息的工具配置打入镜像，请在运行时注入。

```bash
# 普通构建（有缓存，快）
bash scripts/build.sh

# 强制全量重建（依赖有变动时用）
bash scripts/build.sh --no-cache
```

可以通过环境变量覆盖 Python 基础镜像：

```bash
BASE_IMAGE=python:3.12-slim-bookworm bash scripts/build.sh
```

## 运行测试

```bash
# 安装测试依赖（首次）
pip install pytest pytest-asyncio

# 运行全部测试
pytest

# 运行单个测试文件
pytest tests/test_config.py

# 显示详细输出
pytest -v

# 显示详细输出 + 打印 print/log
pytest -v -s
```

测试文件位于 `tests/` 目录，覆盖 config、builder、session、process、learning、trim、otel 各模块。

将 AGNO_TEST_POSTGRES_URL 设置为本地 PostgreSQL 测试实例的连接地址，再运行 `python -m pytest -q`。账号需可连接 postgres 并有建库权限。测试自动创建并清理独立的随机数据库，未设置该变量时跳过 PostgreSQL 集成测试。
