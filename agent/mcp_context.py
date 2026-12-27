"""
agent/mcp_context.py — MCP per-request 上下文

存储当前 asyncio Task 的会话 ID，供 MCPTools.header_provider 读取，
注入到每次工具调用的 x-source-session-id header 中。

格式：
  - 私聊：direct:{userId}
  - 群聊：group:{groupId}
  - 空字符串：未设置

该模块故意独立于 agent/process.py 和 startup/fetch_config.py，
避免循环 import 问题。
"""
from __future__ import annotations

from contextvars import ContextVar
from sabio_client_sdk import TeamchatClient

# 每个 session worker 是独立的 asyncio Task，ContextVar 天然隔离，无竞态问题
current_session_id: ContextVar[str] = ContextVar("current_session_id", default="")
current_sources: ContextVar[dict[str, str] | None] = ContextVar("current_sources", default=None)
current_source_header: ContextVar[str] = ContextVar("current_source_header", default="")
current_sabio_client: ContextVar[TeamchatClient | None] = ContextVar("current_sabio_client", default=None)
