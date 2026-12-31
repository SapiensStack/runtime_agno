**English** · [简体中文](https://github.com/SapiensStack/runtime_agno/blob/main/readme.zh-CN.md)

# Agno Agent Community Edition

## Quickstart

Use a published container image to run an agent without downloading the SDK or building from source.

1. In the Sabio admin console, set `agent.runtime.image` to the published image and version tag.
2. Use `.env.example` to configure the model and agent identity in `agent.runtime.env`. The runtime uses Teamchat's PostgreSQL 18 deployment. Within the same namespace, connect to `agno-pgvector:5432` with an account that can create databases.
3. Create and start an Agno agent in Sabio.

## Requirements

Use Python 3.12 or later. This release uses Agno 3.3.7, MCP 2.4.1 and FastMCP 4.2.11 for fresh deployments. Start each member with a separate empty database. Do not attach an Agno 2.x database. Leave Sabio runtime_version empty for first registration or set it to 3.3.7.

MCP handshake failures stop startup. CodingTools uses framework defaults when no functions are specified. Shell execution requires explicit selection. Automatic deletion is disabled by default. Set AGNO_RUNS_TRIM_ENABLED=true to delete all but the latest 30 runs per idle session at startup and every 600 seconds (AGNO_RUNS_TRIM_KEEP and AGNO_RUNS_TRIM_INTERVAL). The /clear command clears session history and cached usage while preserving long-term memory.

The image includes Node.js, Chrome for Playwright, and the Midscene CLI and SDK. Run `midscene`, `midscene-web` or `midscene-test` for visual automation and end-to-end tests.

Set `MIDSCENE_MODEL_API_KEY`, `MIDSCENE_MODEL_BASE_URL`, `MIDSCENE_MODEL_NAME` and `MIDSCENE_MODEL_FAMILY` according to the selected model's documentation. Environment variables also control advanced options, separate Insight and Planning models, and debugging.

## Tool results and context

The runtime keeps five recent turns in context by default. Offloading and compaction are opt-in. To try offloading on a development agent, set `AGNO_OFFLOAD_TOOL_RESULTS=true` in `agent.runtime.env` and restart.

- Agno stores eligible results longer than `AGNO_OFFLOAD_THRESHOLD_CHARS` (default 16000 characters) in AgentFS in the same PostgreSQL database. Allow schema and table creation. The model can use read_result and search_result. Results over 8000000 bytes or beyond the session quota may be truncated without storage. Trimming individual runs leaves payloads behind.
- When unset, `AGNO_MAX_TOOL_CALLS_FROM_HISTORY` defaults to 2 with offloading and 0 otherwise. Remove an existing explicit 0 or set a positive value to replay recent references. Older references outside this window are not automatically retrieved.
- `AGNO_COMPACTION_ENABLED=true` attempts recovery on context overflow. Also set a positive `AGNO_COMPACTION_AT_TOKENS` to opt into proactive compaction. The SDK then manages the window and may exceed `AGNO_NUM_HISTORY_RUNS`. Thresholds use local estimates. Summaries require additional model calls and preserve original records. A threshold alone does not enable compaction.

## Model configuration

Set `AGNO_MODEL` to `provider:model_id`. For a self-hosted OpenAI-compatible service, use the following settings.

```bash
AGNO_MODEL=custom:qwen3-coder
AGNO_LLM_BASE_URL=https://your-llm.example.com/v1
AGNO_API_KEY=your-api-key
```

The `custom:` provider initializes Agno's `OpenAILike` model and requires `AGNO_LLM_BASE_URL`.

If Chat Completions reports that function tools conflict with the default reasoning effort, you can disable reasoning explicitly.

```bash
AGNO_LLM_REASONING_EFFORT=none
```

When unset, the runtime omits `reasoning_effort` from OpenAI-compatible requests.

## Token usage

On `RunCompletedEvent`, the runtime caches the latest turn's usage per Sabio session and sends it to chat in the `usage` field of the `run_completed` stream metadata. Read the in-memory snapshot or refresh it from a persisted Agno session.

```python
from agent.usage import get_cached_session_usage, fetch_session_usage

cached_usage = get_cached_session_usage(session_id)
latest_usage = await fetch_session_usage(agent, session_id, user_id)
```

Snapshots include `inputTokens`, `outputTokens`, `totalTokens`, cached tokens, reasoning tokens and cost. Agno does not expose the model's context window limit. The runtime estimates `contextWindowUsedTokens` from this turn's `RunMetrics.total_tokens` and marks it with `contextWindowUsedTokensEstimated=true`. Treat it as an estimate.

## Catch up on unread messages

The experimental `catch_up_unread` feature is off by default. To enable it and limit the backlog, set these variables.

```bash
AGNO_CATCH_UP_UNREAD_ENABLED=true
AGNO_CATCH_UP_UNREAD_MAX_AGE_MS=3600000
AGNO_CATCH_UP_UNREAD_MAX_PER_SESSION=100
AGNO_CATCH_UP_UNREAD_CONCURRENCY=2
```

## Logging

`AGNO_LOG_LEVEL` controls both agno-agent and the Python TeamChat SDK.

```bash
# Suppress INFO messages, including [ws recv] entries
AGNO_LOG_LEVEL=WARNING
```

## Build the image

The image installs dependencies including `sabio-client-sdk` from PyPI using `requirements.txt`.

The build copies `.deps/root/` into `/root/`. By default, only placeholders, `.bashrc` and `.local/bin/` are allowed. Explicitly allow any additional public files in `.dockerignore`. Inject secrets, credentials and authenticated tool configurations at runtime. Keep them out of the image.

```bash
# Use cached layers
bash scripts/build.sh

# Rebuild after dependency changes
bash scripts/build.sh --no-cache

# Override the Python base image
BASE_IMAGE=python:3.12-slim-bookworm bash scripts/build.sh
```

## Tests

```bash
pip install pytest pytest-asyncio
pytest                        # Full suite
pytest tests/test_config.py   # One file
pytest -v                     # Verbose output
pytest -v -s                  # Include console output
```

The tests in `tests/` cover configuration, agent construction, sessions, processing, learning, trimming and OpenTelemetry.

Set AGNO_TEST_POSTGRES_URL to a local PostgreSQL test server and run `python -m pytest -q`. The test account needs access to postgres and permission to create databases. The fixture creates and drops its own randomly named database. The PostgreSQL integration test skips when this variable is unset.
