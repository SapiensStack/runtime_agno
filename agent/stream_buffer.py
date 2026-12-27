"""
agent/stream_buffer.py — 接收端流式 meta 缓冲器

agno-agent 在接收其他 agent 发来的 stream event 消息时使用本模块。

协议格式（与发送端对称）：
    正文里的增量文本。

    ![](sabio://stream/v1?event=content_delta&runId=...)

处理规则：
- content_delta：将正文追加到对应 runId 的 buffer，返回 None
- run_completed：取出 buffer 拼接完整内容，返回 (from_user, kind, to, full_content)；清除 buffer
- 其余事件（run_started / tool_call_* / run_error / reasoning_delta）：忽略，返回 None
- 非 stream meta 消息：返回 False（调用方可直接走原有逻辑）
"""
from __future__ import annotations

import logging
from typing import Literal, TypedDict

from sabio_client_sdk import SabioMessageMeta, find_sabio_meta

logger = logging.getLogger(__name__)


class BufferEntry(TypedDict):
    from_user: str
    kind: Literal["direct", "group"]
    to: str
    chunks: list[str]


# run_id → 缓冲条目
_buffers: dict[str, BufferEntry] = {}


def is_marker(content: str) -> bool:
    """判断消息内容是否为 stream event meta 消息。"""
    return find_sabio_meta(content, "stream", 1) is not None


def _stream_delta_text(content: str, meta: SabioMessageMeta) -> str:
    """提取 content_delta 正文，并保留 delta 原始空白。"""
    body = content[:meta.start] + content[meta.end:]
    if content[:meta.start].endswith("\n\n"):
        body = content[:meta.start - 2] + content[meta.end:]
    return body


def handle_marker(
    content: str,
    from_user: str,
    kind: Literal["direct", "group"],
    to: str,
) -> tuple[str, str, str, str] | None:
    """
    处理一条 stream meta 消息。

    Returns:
        - None：消息已被消化（content_delta 入 buffer，或其他事件类型被忽略）；
                  调用方无需做任何事。
        - tuple(from_user, kind, to, full_content)：收到 run_completed 且 buffer 非空，
          返回拼接好的完整内容，调用方应用 full_content 替换 msg.content 后继续处理。
    """
    meta = find_sabio_meta(content, "stream", 1)
    if not meta:
        logger.warning(f"[stream_buffer] failed to parse stream meta, content_prefix={content[:80]!r}")
        return None

    run_id: str = meta.fields.get("runId", "")
    event_type: str = meta.fields.get("event", "")

    if event_type == "content_delta":
        delta = _stream_delta_text(content, meta)
        if not delta or not isinstance(delta, str):
            return None
        if run_id not in _buffers:
            _buffers[run_id] = BufferEntry(from_user=from_user, kind=kind, to=to, chunks=[])
        _buffers[run_id]["chunks"].append(delta)
        return None

    if event_type == "run_completed":
        entry = _buffers.pop(run_id, None)
        if not entry or not entry["chunks"]:
            logger.info(f"[stream_buffer] run_completed but buffer empty, run_id={run_id}")
            return None
        full_content = "".join(entry["chunks"])
        logger.info(
            f"[stream_buffer] run_completed run_id={run_id} "
            f"chunks={len(entry['chunks'])} length={len(full_content)}"
        )
        return (entry["from_user"], entry["kind"], entry["to"], full_content)

    # run_started / tool_call_started / tool_call_completed / run_error / reasoning_delta
    return None
