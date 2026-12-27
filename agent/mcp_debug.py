"""
agent/mcp_debug.py — MCP 调试日志辅助函数

集中维护 MCP 工具来源映射和日志脱敏逻辑，避免在业务流程中散落敏感信息处理。
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("agno-agent.mcp")

_SENSITIVE_KEYWORDS = ("authorization", "api-key", "api_key", "token", "secret", "password", "credential", "x-source-contexts")
_MAX_LOG_TEXT = 2000


@dataclass(frozen=True)
class McpToolDebugInfo:
    """单个 MCP tool 对应的 endpoint 调试信息。"""
    toolkit_name: str
    transport: str
    url: str
    server_id: str


_tool_debug_info_by_name: dict[str, McpToolDebugInfo] = {}


def register_mcp_tool_debug_info(
    *,
    tool_names: list[str],
    toolkit_name: str,
    transport: str,
    url: str,
    server_id: str,
) -> None:
    """记录 MCP tool 到 endpoint 的映射，供 ToolCallStartedEvent 日志使用。"""
    info = McpToolDebugInfo(
        toolkit_name=toolkit_name,
        transport=transport,
        url=url,
        server_id=server_id,
    )
    for name in tool_names:
        if name:
            _tool_debug_info_by_name[name] = info


def get_mcp_tool_debug_info(tool_name: str) -> McpToolDebugInfo | None:
    """按 tool name 查询 MCP endpoint 调试信息。"""
    return _tool_debug_info_by_name.get(tool_name)


def sanitize_for_log(value: Any) -> Any:
    """递归脱敏日志对象，保留结构和字段名。"""
    if isinstance(value, dict):
        return {
            str(k): _redact_scalar(v) if _is_sensitive_key(str(k)) else sanitize_for_log(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize_for_log(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_for_log(item) for item in value]
    return value


def sanitize_headers(headers: dict[str, Any]) -> dict[str, Any]:
    """脱敏 HTTP headers；敏感值仅保留长度和不可逆摘要。"""
    return {
        str(k): _redact_scalar(v) if _is_sensitive_key(str(k)) else v
        for k, v in headers.items()
    }


def compact_json(value: Any) -> str:
    """把对象压缩为单行 JSON，超长时截断，保证日志可读。"""
    try:
        text = json.dumps(sanitize_for_log(value), ensure_ascii=False, default=str, separators=(",", ":"))
    except Exception:
        text = repr(value)
    if len(text) > _MAX_LOG_TEXT:
        return f"{text[:_MAX_LOG_TEXT]}...(truncated)"
    return text


def log_mcp_headers(*, toolkit_name: str, transport: str, url: str, headers: dict[str, Any]) -> None:
    """打印一次 MCP 请求即将使用的 endpoint 和 header。"""
    logger.info(
        "[mcp] request_headers toolkit=%s transport=%s url=%s headers=%s",
        toolkit_name,
        transport,
        url,
        compact_json(sanitize_headers(headers)),
    )


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower()
    return any(part in normalized for part in _SENSITIVE_KEYWORDS)


def _redact_scalar(value: Any) -> str:
    """将敏感值转换为可安全比对的长度与 SHA-256 短指纹。"""
    text = str(value)
    if not text:
        return ""
    fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return f"<redacted len={len(text)} sha256={fingerprint}>"
