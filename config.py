"""
config.py — 纯配置，无业务逻辑

从环境变量读取所有配置常量，import 时即执行（模块级副作用）。
测试时需提前 mock os.environ。

环境变量说明：
    AGNO_TEAMCHAT_SERVER_URL  TeamChat 服务地址
    AGNO_TEAMCHAT_TOKEN        agent 的 api_token
    AGNO_TEAMCHAT_AGENT_ID     agent 的账号 ID
    AGNO_TEAMCHAT_AGENT_NAME   agent 的显示名称
    AGNO_LOG_LEVEL             Python TeamChat SDK 日志级别（可选，如 WARNING）
    AGNO_API_KEY               主模型 API Key（必填）
    AGNO_MODEL                 主模型（必填，格式：provider:model_id）
    AGNO_LLM_BASE_URL          自建 OpenAI-compatible LLM 服务地址（AGNO_MODEL=custom:{modelName} 时必填）
    AGNO_LLM_REASONING_EFFORT  自建 LLM 的推理强度（可选，如 none/low/medium/high）
    AGNO_LEARNING_API_KEY      Learning 模型 API Key（可选，不填则使用 AGNO_API_KEY）
    AGNO_LEARNING_MODEL        Learning 模型（可选，不填则使用 AGNO_MODEL）
    AGNO_LEARNING_ENABLED      是否启用 Learning（1/true/yes 开启，默认关闭）
    AGNO_CATCH_UP_UNREAD_ENABLED         是否启用未读消息追赶（1/true/yes 开启，默认关闭）
    AGNO_CATCH_UP_UNREAD_MAX_AGE_MS      追赶消息最大时间范围，毫秒（默认 3600000）
    AGNO_CATCH_UP_UNREAD_MAX_PER_SESSION 每个会话最多追赶消息数（默认 100）
    AGNO_CATCH_UP_UNREAD_CONCURRENCY     同时处理的会话数（默认 2）
    AGNO_DB_HOST               Postgres 主机地址
    AGNO_DB_PORT               Postgres 端口号
    AGNO_DB_USER               Postgres 用户名
    AGNO_DB_PASSWORD           Postgres 密码
    AGNO_RUNS_TRIM_KEEP                  每个 session 最多保留的 runs 条数（默认 20）
    AGNO_RUNS_TRIM_INTERVAL              DB 裁剪任务间隔秒数（默认 600）
    AGNO_NUM_HISTORY_RUNS               传给 LLM 的最大历史 run 条数（默认 5）
    AGNO_MAX_TOOL_CALLS_FROM_HISTORY     历史中保留的工具调用条数（默认 0，即不保留）
    AGNO_NUM_PAST_SESSIONS_TO_SEARCH     跨 session 搜索时查找的 session 数量（默认 10）
    AGNO_NUM_PAST_SESSION_RUNS_IN_SEARCH 每个历史 session 取的 run 数量（默认 5）
    # DB_NAME 不需要配置，自动取 AGNO_TEAMCHAT_AGENT_ID 作为数据库名
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path


def _read_pyproject() -> dict:
    """读取项目根目录的 pyproject.toml，返回 [project] 表。"""
    toml_path = Path(__file__).parent / "pyproject.toml"
    try:
        with open(toml_path, "rb") as f:
            data = tomllib.load(f)
        return data.get("project", {})
    except Exception:
        return {}


def _require_env(key: str) -> str:
    """读取必填环境变量，缺失时直接 raise RuntimeError。"""
    val = os.environ.get(key)
    if not val:
        raise RuntimeError(f"环境变量 {key} 未设置，请在 .env 中配置")
    return val


# ── TeamChat 连接参数 ──────────────────────────────────────
SERVER_URL  = _require_env("AGNO_TEAMCHAT_SERVER_URL")
API_TOKEN   = _require_env("AGNO_TEAMCHAT_TOKEN")
AGENT_ID    = _require_env("AGNO_TEAMCHAT_AGENT_ID")
AGENT_NAME  = _require_env("AGNO_TEAMCHAT_AGENT_NAME")
AGNO_LOG_LEVEL = os.environ.get("AGNO_LOG_LEVEL", "").strip() or None

# ── 数据库连接参数 ─────────────────────────────────────────
AGNO_DB_HOST     = _require_env("AGNO_DB_HOST")
AGNO_DB_PORT     = _require_env("AGNO_DB_PORT")
AGNO_DB_USER     = _require_env("AGNO_DB_USER")
AGNO_DB_PASSWORD = _require_env("AGNO_DB_PASSWORD")
DB_NAME          = AGENT_ID  # 数据库名自动取 agent id
DB_URL           = f"postgresql://{AGNO_DB_USER}:{AGNO_DB_PASSWORD}@{AGNO_DB_HOST}:{AGNO_DB_PORT}/{DB_NAME}"

# ── 主模型参数 ────────────────────────────────────────────
API_KEY = _require_env("AGNO_API_KEY")
MODEL   = _require_env("AGNO_MODEL")
LLM_BASE_URL = os.environ.get("AGNO_LLM_BASE_URL", "").strip()
LLM_REASONING_EFFORT = os.environ.get("AGNO_LLM_REASONING_EFFORT", "").strip() or None

# ── Learning 模型参数 ─────────────────────────────────────
LEARNING_API_KEY = os.environ.get("AGNO_LEARNING_API_KEY", "").strip() or API_KEY
LEARNING_MODEL   = os.environ.get("AGNO_LEARNING_MODEL",   "").strip() or MODEL
LEARNING_ENABLED = os.environ.get("AGNO_LEARNING_ENABLED", "").strip().lower() in ("1", "true", "yes")

# ── 未读消息追赶参数 ──────────────────────────────────────
CATCH_UP_UNREAD_ENABLED = os.environ.get("AGNO_CATCH_UP_UNREAD_ENABLED", "").strip().lower() in ("1", "true", "yes")
CATCH_UP_UNREAD_MAX_AGE_MS = int(os.environ.get("AGNO_CATCH_UP_UNREAD_MAX_AGE_MS", "3600000"))
CATCH_UP_UNREAD_MAX_PER_SESSION = int(os.environ.get("AGNO_CATCH_UP_UNREAD_MAX_PER_SESSION", "100"))
CATCH_UP_UNREAD_CONCURRENCY = int(os.environ.get("AGNO_CATCH_UP_UNREAD_CONCURRENCY", "2"))

# ── 运行时环境参数 ─────────────────────────────────────────
DEBUG_MODE    = os.environ.get("AGNO_DEBUG_MODE", "").strip().lower() in ("1", "true", "yes")
# 镜像名和版本号从 pyproject.toml 读取
_pyproject    = _read_pyproject()
TC_IMAGE_NAME = _pyproject.get("name", "")
TC_IMAGE_TAG  = _pyproject.get("version", "")

# ── DB 裁剪参数 ───────────────────────────────────────────
# 每个 session 最多保留的 runs 条数，需大于 num_history_runs，留一定余量
RUNS_TRIM_KEEP     = int(os.environ.get("AGNO_RUNS_TRIM_KEEP",     "30"))
# 裁剪任务执行间隔（秒）
RUNS_TRIM_INTERVAL = int(os.environ.get("AGNO_RUNS_TRIM_INTERVAL", "600"))

# ── 历史消息参数 ──────────────────────────────────────────
# 传给 LLM 的最大历史 run 条数。
# 用 run 粒度裁剪可以避免把 tool_use / tool_result 拆散后再注入模型。
NUM_HISTORY_RUNS                = int(os.environ.get("AGNO_NUM_HISTORY_RUNS",                "5"))
# 历史中保留的工具调用条数，0 表示不保留任何工具调用消息
MAX_TOOL_CALLS_FROM_HISTORY     = int(os.environ.get("AGNO_MAX_TOOL_CALLS_FROM_HISTORY",     "0"))
# 跨 session 语义搜索时查找的历史 session 数量
NUM_PAST_SESSIONS_TO_SEARCH     = int(os.environ.get("AGNO_NUM_PAST_SESSIONS_TO_SEARCH",     "10"))
# 每个历史 session 取的 run 数量
NUM_PAST_SESSION_RUNS_IN_SEARCH = int(os.environ.get("AGNO_NUM_PAST_SESSION_RUNS_IN_SEARCH", "5"))
