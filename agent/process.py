"""
agent/process.py — 消息推理处理核心

负责：
- StreamEventType：流式事件类型枚举
- _is_text_message：判断是否为文本类消息
- _send_stream_event：发送流式事件 meta
- _send_reasoning_stream：发送推理思考内容
- typing_heartbeat：typing 心跳协程
- _upsert_run_to_session：读取/追加/写回 session run
- record_messages：消息静默写入 session（群聊未@消息 / 被中断消息，私聊群聊通用）
- process_messages：消息推理流程（支持单条/批量，流式模式）
- process_message：单条消息兼容接口（委托 process_messages）
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import tempfile
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Optional, Union
from uuid import NAMESPACE_URL, uuid5

from agno.media import Audio as AgnoAudio
from agno.media import File as AgnoFile
from agno.media import Image as AgnoImage
from agno.media import Video as AgnoVideo
from agno.models.message import Message
from agno.run.agent import (
    ReasoningContentDeltaEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunContentEvent,
    RunErrorEvent,
    RunOutput,
    RunStartedEvent,
    ToolCallCompletedEvent,
    ToolCallStartedEvent,
)
from agno.run.base import RunStatus
from agent.history import persist_run, run_history_write

from sabio_client_sdk import (
    AttachmentLoadError,
    ChatMessage,
    SendMessageOptions,
    SendStreamEventOptions,
    SendTypingOptions,
    TeamchatClient,
    append_sabio_meta,
    build_sabio_meta,
    download_sabio_attachment,
    download_sabio_image,
    extract_local_message_attachment_references,
    extract_sabio_file_attachment_references,
    find_sabio_meta,
    is_sabio_attachment_url,
    strip_sabio_meta,
)

from agent import desktop
from config import AGENT_ID, AGENT_NAME, API_TOKEN, SERVER_URL, DESKTOP_ENABLED
from agent.builder import get_agent, get_base_additional_context
from i18n.messages import get_msg
from agent.learning import enqueue_learning, is_enabled as learning_is_enabled, build_context as learning_build_context
from agent.mcp_context import current_session_id as _current_session_id
from agent.mcp_context import current_sabio_client, current_sources
from agent.mcp_debug import compact_json, get_mcp_tool_debug_info
from agent.usage import cache_session_usage, fetch_session_usage

logger = logging.getLogger(__name__)


def _split_complete_markdown_resource_prefix(content: str) -> tuple[str, str]:
    """拆出完整文本前缀，暂存流式输出末尾未闭合的图片或附件链接。

    Markdown 图片 ``![alt](path)`` 和文件链接 ``[name](path)`` 都使用
    ``[label](target)`` 结构。若流式 chunk 在该结构中间结束，调用方应先保留
    返回的 pending 尾缀，与后续 chunk 拼接后再发送，确保附件上传逻辑能够看到
    完整路径。流结束时仍未闭合的 pending 必须原样发送，避免改变模型回复文本。
    """
    search_from = 0
    while True:
        opener = content.find("[", search_from)
        if opener < 0:
            return content, ""
        pending_start = opener - 1 if opener > 0 and content[opener - 1] == "!" else opener
        label_end = content.find("]", opener + 1)
        if label_end < 0:
            return content[:pending_start], content[pending_start:]
        if label_end + 1 >= len(content):
            return content[:pending_start], content[pending_start:]
        if content[label_end + 1] != "(":
            search_from = label_end + 1
            continue
        target_end = content.find(")", label_end + 2)
        if target_end < 0:
            return content[:pending_start], content[pending_start:]
        search_from = target_end + 1


async def _upload_reply_attachments(
    client: TeamchatClient,
    content: str,
    *,
    kind: Literal["direct", "group"],
    to: str,
) -> list[str]:
    """由 Agno 运行时读取并上传回复中的本地附件，单个失败时保留原链接回退。"""
    attachment_ids: list[str] = []
    for reference in extract_local_message_attachment_references(content):
        try:
            attachment = await client.upload_message_attachment(
                file_path=reference.file_path,
                source_ref=reference.source_ref,
                kind=kind,
                to=to,
            )
            attachment_ids.append(attachment.id)
        except Exception as error:
            logger.warning(
                "[attachment] 回复附件上传失败，保留原链接 source_ref=%s: %s",
                reference.source_ref,
                error,
            )
    return attachment_ids

# ── 多模态附件工具函数 ────────────────────────────────────────────────────────

# 匹配 Markdown 图片语法：![alt](url)
_MD_IMAGE_RE = re.compile(r'(!\[[^\]]*\]\([^)]+\))')
_MD_IMAGE_URL_RE = re.compile(r'!\[[^\]]*\]\(([^)]+)\)')
_MD_ATTACHMENT_RE = re.compile(r'\[(📎|🎤)\s+((?:\\.|[^\]])+)\]\(([^)]+)\)')

# 匹配 Markdown code span / fenced code block，用于屏蔽其中的内容
# fenced block (``` 或 ~~~) 优先，再匹配行内 code span (`...`)
_MD_CODE_RE = re.compile(r'```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`')


def _code_spans(text: str) -> list[tuple[int, int]]:
    """返回文本中所有 code span / fenced code block 的 [start, end) 区间列表。"""
    return [(m.start(), m.end()) for m in _MD_CODE_RE.finditer(text)]


def _in_code_span(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    """判断 [start, end) 是否完全落在某个 code span 区间内。"""
    return any(cs <= start and end <= ce for cs, ce in spans)


class FileLoadError(Exception):
    """附件加载失败，携带原始 URL 和失败原因用于错误提示。

    unsupported_type=True 表示文件类型不受支持（非图片附件），
    此时应向用户回复类型不支持的提示，而不是"加载失败"。
    """
    def __init__(self, url: str, reason: str, unsupported_type: bool = False) -> None:
        self.url = url
        self.reason = reason
        self.unsupported_type = unsupported_type
        super().__init__(f"attachment load failed url={url!r}: {reason}")


def _is_sabio_meta_url(url: str) -> bool:
    """判断 Markdown 图片 URL 是否为 Sabio 机器 meta。"""
    normalized = url.strip().strip("<>")
    return normalized.startswith("sabio://")


def _strip_sabio_meta_for_multimodal(text: str) -> str:
    """多模态解析前移除 Sabio meta，避免被当成真实图片附件。"""
    if "sabio://" not in text:
        return text
    stripped = strip_sabio_meta(text)
    return stripped if stripped else ""


def _url_to_agno_image(url: str) -> AgnoImage:
    """将图片 URL 转换为 agno Image 对象。

    - http(s) URL → Image(url=url)，由后续物化阶段处理 Sabio 附件
    - 其他路径 → 禁止读取，避免聊天内容触发本地文件泄露
    """
    if url.startswith("http://") or url.startswith("https://"):
        return AgnoImage(url=url)

    raise FileLoadError(url, "禁止从聊天消息读取本地图片路径")


async def _write_attachment_temp_file(file_name: str, content: bytes) -> str:
    """将附件写入本次推理使用的临时文件，避免二进制进入 session JSON。"""
    suffix = Path(file_name).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,16}", suffix):
        suffix = ".bin"
    file_descriptor, file_path = tempfile.mkstemp(prefix="sabio-attachment-", suffix=suffix)
    os.close(file_descriptor)
    await asyncio.to_thread(Path(file_path).write_bytes, content)
    return file_path


async def build_multimodal_input(text: str) -> Union[str, Message]:
    """将可能包含 Markdown 附件的文本构建为 agno arun() 的 input 参数。

    支持三种 Markdown 链接语法：
    - ![alt](url)  图片语法 → 转为 agno Image 对象，放入 Message.images
    - [📎 name](url) / [🎤 语音 N秒](url)  附件语法 → 按 MIME 放入 Message.files/audio/videos
    - [text](url)  普通链接语法 → 保留为纯文本

    - 消息中不含附件 Markdown → 原样返回字符串（保持原有逻辑不变）
    - 消息中含图片 Markdown → 返回 Message(content=text_without_img, images=[...])
      agno 会根据底层模型（OpenAI/Anthropic/Gemini 等）自动转换为正确的多模态格式
    - 不支持的文件附件 → 保留为文本并提示
    - 非 http(s) 图片路径 → 抛出 FileLoadError，由调用方回复错误，不发起 LLM 调用
    """
    # Sabio meta 使用 Markdown 图片语法承载，但不是用户附件；
    # 多模态解析前先移除，避免 sabio://... 被当成本地文件路径加载。
    text = _strip_sabio_meta_for_multimodal(text)
    references = extract_sabio_file_attachment_references(text)

    # 先计算 code span 区间，避免误匹配反引号内的 Markdown 链接
    code_spans = _code_spans(text)

    # 先扫描是否有图片附件（且不在 code span 内）
    has_image = False
    for m in _MD_IMAGE_RE.finditer(text):
        if _in_code_span(m.start(), m.end(), code_spans):
            continue
        url_match = _MD_IMAGE_URL_RE.fullmatch(m.group(1))
        if url_match and _is_sabio_meta_url(url_match.group(1)):
            continue
        has_image = True
        break
    if not has_image and not references:
        return text  # 无图片附件，快速返回（普通链接保留为文本）

    # 提取所有图片 URL，构建 AgnoImage 列表；同时把图片 token 从文本中移除
    images: list[AgnoImage] = []
    text_parts: list[str] = []
    prev_end = 0

    for m in _MD_IMAGE_RE.finditer(text):
        if _in_code_span(m.start(), m.end(), code_spans):
            continue

        # 图片 token 前的文字片段保留
        prefix = text[prev_end:m.start()]
        if prefix:
            text_parts.append(prefix)

        token = m.group(1)
        url_match = _MD_IMAGE_URL_RE.fullmatch(token)
        if url_match:
            img = _url_to_agno_image(url_match.group(1))  # 失败直接抛 FileLoadError
            images.append(img)
        else:
            # 正则理论上不会走到这里，保险处理
            text_parts.append(token)

        prev_end = m.end()

    # 末尾剩余文字
    suffix = text[prev_end:]
    if suffix:
        text_parts.append(suffix)

    clean_text = "".join(text_parts).strip()

    materialized_images: list[AgnoImage] = []
    for image in images:
        if image.url and is_sabio_attachment_url(image.url):
            try:
                downloaded = await download_sabio_image(image.url, SERVER_URL, API_TOKEN)
            except AttachmentLoadError as exc:
                raise FileLoadError(exc.url, exc.reason, exc.unsupported_type) from exc
            encoded = base64.b64encode(downloaded.content).decode("ascii")
            materialized_images.append(AgnoImage(url=f"data:{downloaded.mime_type};base64,{encoded}"))
        else:
            materialized_images.append(image)
    if not references:
        if not materialized_images:
            return clean_text or text
        return Message(role="user", content=clean_text or None, images=materialized_images)

    files: list[AgnoFile] = []
    audio: list[AgnoAudio] = []
    videos: list[AgnoVideo] = []
    consumed_urls: set[str] = set()
    unsupported_names: list[str] = []
    temporary_paths: list[str] = []
    try:
        for reference in references:
            try:
                downloaded = await download_sabio_attachment(
                    reference.url,
                    reference.file_name,
                    SERVER_URL,
                    API_TOKEN,
                )
            except AttachmentLoadError as exc:
                raise FileLoadError(exc.url, exc.reason, exc.unsupported_type) from exc

            file_path = await _write_attachment_temp_file(downloaded.file_name, downloaded.content)
            if downloaded.mime_type.startswith("audio/"):
                audio.append(AgnoAudio(filepath=file_path, mime_type=downloaded.mime_type))
            elif downloaded.mime_type.startswith("video/"):
                videos.append(AgnoVideo(filepath=file_path, mime_type=downloaded.mime_type))
            elif _is_agno_file_mime(downloaded.mime_type):
                files.append(AgnoFile(
                    filepath=file_path,
                    mime_type=downloaded.mime_type,
                    filename=downloaded.file_name,
                    size=downloaded.size,
                ))
            else:
                await asyncio.to_thread(Path(file_path).unlink, missing_ok=True)
                unsupported_names.append(downloaded.file_name)
                continue
            temporary_paths.append(file_path)
            consumed_urls.add(reference.url)
    except Exception:
        for file_path in temporary_paths:
            await asyncio.to_thread(Path(file_path).unlink, missing_ok=True)
        raise

    clean_text = _remove_consumed_attachment_markdown(
        clean_text,
        consumed_urls,
    ).strip()
    if unsupported_names:
        names = "、".join(unsupported_names)
        clean_text = f"{clean_text}\n\n提示：当前模型可能无法直接读取附件：{names}".strip()
    return Message(
        role="user",
        content=clean_text or None,
        images=materialized_images or None,
        files=files or None,
        audio=audio or None,
        videos=videos or None,
    )


def _is_agno_file_mime(mime_type: str) -> bool:
    """判断附件是否属于 Agno File 支持的文档或文本类型。"""
    return mime_type.startswith("text/") or mime_type in {
        "application/json",
        "application/pdf",
        "application/msword",
        "application/vnd.ms-excel",
        "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }


def _remove_consumed_attachment_markdown(content: str | None, urls: set[str]) -> str:
    """仅移除已成功转换为原生媒体且位于 code span 外的附件标记。"""
    if not content or not urls:
        return content or ""
    code_spans = _code_spans(content)
    parts: list[str] = []
    previous_end = 0
    for match in _MD_ATTACHMENT_RE.finditer(content):
        if _in_code_span(match.start(), match.end(), code_spans) or match.group(3).strip().strip("<>") not in urls:
            continue
        parts.append(content[previous_end:match.start()])
        previous_end = match.end()
    parts.append(content[previous_end:])
    return "".join(parts)


# ── 流式事件类型枚举 ─────────────────────────────────────────────────────────

class StreamEventType(str, Enum):
    """流式 meta 协议支持的事件类型。"""

    RUN_STARTED = "run_started"
    CONTENT_DELTA = "content_delta"
    REASONING_DELTA = "reasoning_delta"
    TOOL_CALL_STARTED = "tool_call_started"
    TOOL_CALL_COMPLETED = "tool_call_completed"
    RUN_ERROR = "run_error"
    RUN_COMPLETED = "run_completed"


# ── 工具函数 ─────────────────────────────────────────────────────────────────

def _is_text_message(content: str) -> bool:
    """判断消息是否为文本类消息（普通文本 或 content_delta 类型的流式事件）。"""
    meta = find_sabio_meta(content, "stream", 1)
    if not meta:
        return True  # 普通文本，直接记录
    return meta.fields.get("event") == StreamEventType.CONTENT_DELTA.value


def _build_stream_event_content(run_id: str, event_type: StreamEventType, data: dict) -> str:
    """按 sabio://stream/v1 生成流式事件消息正文。"""
    content = ""
    fields: dict[str, object] = {
        "event": event_type.value,
        "runId": run_id,
    }
    for key, value in data.items():
        if event_type == StreamEventType.CONTENT_DELTA and key == "delta":
            content = str(value or "")
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            fields[key] = value
        else:
            fields[key] = json.dumps(value, ensure_ascii=False)

    meta = build_sabio_meta("stream", fields)
    if event_type == StreamEventType.CONTENT_DELTA:
        return f"{content}\n\n{meta}" if content else meta
    return append_sabio_meta(content, meta)


async def _send_stream_event(
    client: TeamchatClient,
    kind: Literal["direct", "group"],
    to: str,
    run_id: str,
    event_type: StreamEventType,
    data: dict,
    source_message_id: Optional[str] = None,
) -> None:
    """发送流式事件 meta（走 send_message，前端通过 sabio://stream/v1 识别）。"""
    content = _build_stream_event_content(run_id, event_type, data)
    logger.info(f"[stream] event={event_type} run_id={run_id}")
    attachment_ids = await _upload_reply_attachments(client, content, kind=kind, to=to)
    await client.send_message(SendMessageOptions(
        kind=kind,
        to=to,
        content=content,
        source_message_id=source_message_id,
        attachment_ids=attachment_ids,
    ))


async def _send_reasoning_stream(
    client: TeamchatClient,
    kind: Literal["direct", "group"],
    to: str,
    run_id: str,
    data: dict,
) -> None:
    """发送推理思考内容（走独立 stream 通道，不存库、不进消息监控列表）。"""
    logger.info(f"[stream] reasoning run_id={run_id}")
    await client.send_stream_event(SendStreamEventOptions(
        kind=kind, to=to, run_id=run_id, event_type=StreamEventType.REASONING_DELTA.value, data=data,
    ))


async def typing_heartbeat(client: TeamchatClient, msg: ChatMessage, reply_to: str, stop_event: asyncio.Event) -> None:
    """每 8 秒重发一次 typing start，stop_event 被设置后立即退出，不再发送新的 start。"""
    cycle = 0
    while True:
        try:
            # 等待 8 秒或 stop_event 被设置（以先发生的为准）
            await asyncio.wait_for(stop_event.wait(), timeout=8.0)
            # stop_event 被设置了，立即退出循环
            logger.info(f"[typing] heartbeat exiting after {cycle} cycles (stop_event set)")
            return
        except asyncio.TimeoutError:
            # 8 秒到了，发送 start
            cycle += 1
            logger.info(f"[typing] heartbeat cycle={cycle} send start to={reply_to}")
            client.send_typing(SendTypingOptions(kind=msg.kind, to=reply_to, status="start"))


async def _upsert_run_to_session(run: RunOutput) -> None:
    await run_history_write(persist_run, get_agent().db, run)


async def record_messages(msgs: list[ChatMessage]) -> None:
    """将消息静默写入 session 历史（不推理、不回复）。

    两种典型场景：
    1. 群聊未@消息：agent 不参与回复，但消息进入 session 历史，
       让 agent 在后续被@时能感知到之前的群聊内容。
    2. 推理被中断时，将尚未处理完的消息写入历史，
       确保后续推理的上下文中能看到。

    只记录文本类消息，工具调用、状态事件等非文本消息不写入。
    兼容私聊和群聊场景。
    """
    if not msgs:
        return
    last_msg = msgs[-1]
    session_id = f"direct:{last_msg.from_user}" if last_msg.is_direct() else f"group:{last_msg.to}"
    session_user_id = last_msg.from_user if last_msg.is_direct() else last_msg.to
    texts = [m for m in msgs if _is_text_message(m.content)]
    if not texts:
        return
    agent = get_agent()
    batch_key = json.dumps([agent.id, session_id, [m.id for m in texts]])
    run = RunOutput(
        run_id=str(uuid5(NAMESPACE_URL, batch_key)),
        agent_id=agent.id,
        agent_name=agent.name,
        session_id=session_id,
        user_id=session_user_id,
        messages=[Message(role="user", content=_build_sender_input(m)) for m in texts],
        status=RunStatus.completed,
    )
    try:
        await _upsert_run_to_session(run)
    except Exception:
        logger.exception("消息落库失败 session=%s run=%s source_ids=%s", session_id, run.run_id, [m.id for m in texts])
        raise
    logger.info("[record_messages] 已保存 session=%s run=%s count=%d", session_id, run.run_id, len(texts))


async def process_message(client: TeamchatClient, msg: ChatMessage, lang: str = "en") -> None:
    """处理单条消息（兼容旧接口，内部委托 process_messages）。"""
    await process_messages(client, [msg], lang=lang)


def _build_sender_tag(msg: ChatMessage) -> str:
    """根据聊天类型构建发送者元数据。"""
    if msg.is_direct():
        return f"[from: {msg.from_name} ({msg.from_user})] [ts: {msg.ts}] [id: {msg.id}]"
    group_name = msg.group_name or msg.to
    return f"[group: {group_name} ({msg.to})] [from: {msg.from_name} ({msg.from_user})] [ts: {msg.ts}] [id: {msg.id}]"


def _append_sender_tag(input_value: Union[str, Message], msg: ChatMessage) -> Union[str, Message]:
    """在协议清理和附件解析完成后，将 senderTag 追加到模型输入末尾。"""
    sender_tag = _build_sender_tag(msg)
    if isinstance(input_value, str):
        return f"{input_value}\n\n{sender_tag}"

    content = input_value.content
    if isinstance(content, list):
        tagged_content = [*content, {"type": "text", "text": sender_tag}]
    else:
        tagged_content = f"{content}\n\n{sender_tag}" if content else sender_tag
    return input_value.model_copy(update={"content": tagged_content})


def _build_sender_input(msg: ChatMessage) -> str:
    """为写入历史的消息清理协议 meta 并追加发送者元数据。"""
    user_input = _strip_sabio_meta_for_multimodal(msg.clean_content(AGENT_ID))
    return f"{user_input}\n\n{_build_sender_tag(msg)}"


async def process_messages(client: TeamchatClient, msgs: list[ChatMessage], lang: str = "en") -> None:
    """处理一条或多条消息的推理流程（流式模式）。

    将所有消息构建为 List[Message] 一次性传给 agent.arun，
    agent 看到完整上下文后生成一条综合回复。单条消息时行为与原 process_message 一致。
    """
    if not msgs:
        return

    last_msg = msgs[-1]
    # 回复目标：私聊回给发送方，群聊回到群组
    reply_to = last_msg.from_user if last_msg.is_direct() else last_msg.to

    for m in msgs:
        logger.info(f"[{m.kind}] {m.from_name}({m.from_user}): {m.clean_content(AGENT_ID)[:80]}")

    # 发送 typing start，并启动心跳防止 10s 超时清除
    logger.info(f"[typing] send start to={reply_to}")
    client.send_typing(SendTypingOptions(kind=last_msg.kind, to=reply_to, status="start"))
    stop_event = asyncio.Event()
    heartbeat_task = asyncio.create_task(typing_heartbeat(client, last_msg, reply_to, stop_event))

    session_id = f"direct:{last_msg.from_user}" if last_msg.is_direct() else f"group:{last_msg.to}"
    # 注入当前会话 ID 到 ContextVar（agent/mcp_context.py），
    # fetch_config.py 的 MCPTools.header_provider 会读取它，
    # 附加到每次工具调用的 x-source-session-id header，
    # sabio MCP server 据此执行 teamchat_send 路由逻辑
    _ctx_token = _current_session_id.set(session_id)
    _source_token = current_sources.set(
        {last_msg.from_user: last_msg.id} if last_msg.from_user and last_msg.from_user != "system" else {}
    )
    _client_token = current_sabio_client.set(client)
    desk = desktop.ResidentClient(last_msg.id, last_msg.from_user) if DESKTOP_ENABLED and last_msg.is_direct() else None
    desktop_token = desktop.current.set(desk)
    temporary_media_paths: set[str] = set()
    try:
        # session_id 设计：私聊以用户 id 隔离，群聊以群组 id 隔离

        # session_user_id：用于 agno sessions 表写保护，必须在同一 session 内保持固定
        # 私聊固定为发消息的用户，群聊固定为群组 id（避免不同成员发消息导致 upsert WHERE 不匹配）
        session_user_id = last_msg.from_user if last_msg.is_direct() else last_msg.to

        # ── 构建 arun input ──
        # 遍历所有消息，每条拼发送者信息 + 处理多模态附件，组装为 List[Message]
        # 构建 multimodal input：有附件时返回 Message(content=[...]) 交错块，否则原样字符串
        # 非 http(s) 附件读取失败时直接回复错误，不发起 LLM 调用
        arun_inputs: list[Any] = []
        for m in msgs:
            user_input = m.clean_content(AGENT_ID)
            try:
                arun_input = await build_multimodal_input(user_input)
            except FileLoadError as e:
                logger.warning(f"[multimodal] 附件处理失败，跳过该条消息: {e}")
                if e.unsupported_type:
                    error_msg = get_msg("attachment_unsupported", lang, url=e.url)
                else:
                    error_msg = get_msg("attachment_load_failed", lang, reason=e.reason, url=e.url)
                await client.send_message(
                    SendMessageOptions(kind=m.kind, to=reply_to, content=error_msg, source_message_id=m.id)
                )
                continue

            arun_input = _append_sender_tag(arun_input, m)
            if isinstance(arun_input, Message):
                for media in [*(arun_input.files or []), *(arun_input.audio or []), *(arun_input.videos or [])]:
                    if media.filepath:
                        temporary_media_paths.add(str(media.filepath))
            if isinstance(arun_input, str):
                arun_inputs.append(Message(role="user", content=arun_input))
            elif isinstance(arun_input, Message):
                arun_inputs.append(arun_input)
            else:
                arun_inputs.append(Message(role="user", content=str(arun_input)))

        if not arun_inputs:
            return

        # 单条时传 Message 对象，多条时传 List[Message]
        final_input: Any = arun_inputs[0] if len(arun_inputs) == 1 else arun_inputs

        # 流式模式下自己控制所有消息发送，清空 post_hooks
        agent = get_agent()
        agent.post_hooks = []

        run_id: Optional[str] = None
        run_ended = False
        run_usage: dict[str, Any] | None = None

        # ── stream meta 通道 buffer（RUN_STARTED/CONTENT_DELTA/TOOL_* /RUN_ERROR/RUN_COMPLETED）──
        _stream_buffer: Optional[tuple[StreamEventType, dict]] = None
        _stream_pending_text = ""

        async def _flush_stream(*, flush_pending: bool = False) -> None:
            """发送当前事件，并跨事件暂存未闭合的 Markdown 资源尾缀。"""
            nonlocal _stream_buffer, _stream_pending_text
            if _stream_buffer is not None:
                evt_type, data = _stream_buffer
                _stream_buffer = None
                if evt_type == StreamEventType.CONTENT_DELTA:
                    combined_text = _stream_pending_text + str(data.get("delta") or "")
                    complete_text, _stream_pending_text = _split_complete_markdown_resource_prefix(combined_text)
                    if complete_text:
                        await _send_stream_event(
                            client, last_msg.kind, reply_to, run_id or "",
                            evt_type, {**data, "delta": complete_text},
                            source_message_id=last_msg.id,
                        )
                else:
                    await _send_stream_event(
                        client, last_msg.kind, reply_to, run_id or "",
                        evt_type, data,
                        source_message_id=last_msg.id,
                    )

            # run 终止后不会再有 chunk 补全资源语法，必须原样发送剩余文本。
            if flush_pending and _stream_pending_text:
                pending_text = _stream_pending_text
                _stream_pending_text = ""
                await _send_stream_event(
                    client, last_msg.kind, reply_to, run_id or "",
                    StreamEventType.CONTENT_DELTA, {"delta": pending_text},
                    source_message_id=last_msg.id,
                )

        async def _buffer_stream(evt_type: StreamEventType, data: dict) -> None:
            nonlocal _stream_buffer
            if _stream_buffer:
                last_type, last_data = _stream_buffer
                if last_type == evt_type:
                    if evt_type == StreamEventType.CONTENT_DELTA:
                        last_data["delta"] += data["delta"]
                    else:
                        last_data.update(data)
                    _stream_buffer = (evt_type, last_data)
                    return
                await _flush_stream()
            _stream_buffer = (evt_type, data.copy())

        # ── 推理思考内容（实时发送，避免缓存到 RunCompletedEvent 导致前端来不及展示）────
        async def _send_reasoning_delta(delta: str) -> None:
            if run_id:
                await _send_reasoning_stream(
                    client, last_msg.kind, reply_to, run_id,
                    {"delta": delta},
                )

        # arun() 前注入 learning context 到 additional_context（system message 级别，语义正确）
        # 说明：learning context 属于 agent 的"背景知识"，放在 system message 内比拼在 user message 里更合理：
        #   1. 不污染 user message，不会被存进历史 runs
        #   2. input_with_sender 保持干净，只含用户当前这条消息
        #   3. session_worker 串行保证无并发竞争，直接改 agent.additional_context 安全
        if learning_is_enabled():
            try:
                learning_prefix = await learning_build_context(
                    user_id=session_user_id,
                    session_id=session_id,
                )
                base_ctx = get_base_additional_context()
                if learning_prefix:
                    agent.additional_context = f"{base_ctx}\n\n{learning_prefix}"
                else:
                    agent.additional_context = base_ctx
            except Exception as e:
                logger.warning(f"[learning] build_context 失败（不影响主流程）: {e}")
                agent.additional_context = get_base_additional_context()
        else:
            agent.additional_context = get_base_additional_context()

        async for event in agent.arun(
            final_input,
            stream=True,
            stream_events=True,
            session_id=session_id,
            user_id=session_user_id,
        ):
            if isinstance(event, RunStartedEvent):
                run_id = event.run_id
                logger.info(f"[stream] RunStartedEvent run_id={run_id} model={event.model}")
                if run_id:
                    await _buffer_stream(
                        StreamEventType.RUN_STARTED,
                        {"model": event.model, "model_provider": event.model_provider},
                    )
                    if desk:
                        desk.run = run_id
            elif isinstance(event, RunContentEvent):
                delta = str(event.content or "")
                r_delta = str(event.reasoning_content or "")
                if delta and run_id:
                    await _buffer_stream(
                        StreamEventType.CONTENT_DELTA,
                        {"delta": delta},
                    )
                if r_delta and run_id:
                    await _send_reasoning_delta(r_delta)
            elif isinstance(event, ReasoningContentDeltaEvent):
                r_delta = str(event.reasoning_content or "")
                if r_delta and run_id:
                    await _send_reasoning_delta(r_delta)
            elif isinstance(event, ToolCallStartedEvent) and event.tool:
                mcp_debug = get_mcp_tool_debug_info(event.tool.tool_name)
                if mcp_debug:
                    logger.info(
                        "[stream] ToolCallStartedEvent tool=%s args=%s mcp_toolkit=%s mcp_server_id=%s mcp_transport=%s mcp_url=%s",
                        event.tool.tool_name,
                        compact_json(event.tool.tool_args),
                        mcp_debug.toolkit_name,
                        mcp_debug.server_id,
                        mcp_debug.transport,
                        mcp_debug.url,
                    )
                else:
                    logger.info(
                        "[stream] ToolCallStartedEvent tool=%s args=%s",
                        event.tool.tool_name,
                        compact_json(event.tool.tool_args),
                    )
                if run_id:
                    await _buffer_stream(
                        StreamEventType.TOOL_CALL_STARTED,
                        {
                            "tool_name": event.tool.tool_name,
                            "tool_args": event.tool.tool_args,
                        },
                    )
            elif isinstance(event, ToolCallCompletedEvent) and event.tool:
                logger.info(f"[stream] ToolCallCompletedEvent tool={event.tool.tool_name}")
                if run_id:
                    await _buffer_stream(
                        StreamEventType.TOOL_CALL_COMPLETED,
                        {
                            "tool_name": event.tool.tool_name,
                            "tool_result": event.tool.result,
                        },
                    )
            elif isinstance(event, RunCompletedEvent):
                if desk and desk.active:
                    await desk.complete()
                run_ended = True
                run_usage = cache_session_usage(session_id, event.metrics)
                if run_usage is not None:
                    logger.info(
                        "[%s] usage=%s",
                        session_id,
                        json.dumps(run_usage, separators=(",", ":")),
                    )
                await _flush_stream(flush_pending=True)  # 终态前原样排空未闭合资源文本
                if run_id:
                    await _send_stream_event(
                        client, last_msg.kind, reply_to, run_id,
                        StreamEventType.RUN_COMPLETED,
                        {"final": True, "usage": run_usage} if run_usage is not None else {"final": True},
                        source_message_id=last_msg.id,
                    )
            elif isinstance(event, RunCancelledEvent):
                run_ended = True
                await _flush_stream(flush_pending=True)
                if run_id:
                    await _send_stream_event(
                        client, last_msg.kind, reply_to, run_id,
                        StreamEventType.RUN_COMPLETED, {"final": True, "interrupted": True},
                        source_message_id=last_msg.id,
                    )
            elif isinstance(event, RunErrorEvent):
                run_ended = True
                await _flush_stream(flush_pending=True)  # 错误终态前也不能丢失原始文本
                logger.info(f"[stream] RunErrorEvent error={str(event.content or '未知错误')[:80]}")
                if run_id:
                    await _buffer_stream(
                        StreamEventType.RUN_ERROR,
                        {"error": str(event.content or "unknown error")},
                    )
            else:
                logger.debug("[stream] unhandled event type=%s", type(event).__name__)

        logger.info(f"[{session_id}] arun 完成 (msgs={len(msgs)})")

        # arun() 结束后，把本次 run 的 messages 投入 learning 队列（非阻塞，不影响响应延迟）
        if learning_is_enabled() and run_id:
            try:
                current_run = await asyncio.to_thread(agent.db.get_run, run_id)
                if (isinstance(current_run, RunOutput) and current_run.session_id == session_id
                        and current_run.user_id == session_user_id and current_run.messages):
                    await enqueue_learning(
                        messages=current_run.messages,
                        user_id=session_user_id,
                        session_id=session_id,
                    )
                else:
                    logger.warning("[learning] 未找到本轮消息 session=%s run=%s", session_id, run_id)
            except Exception as e:
                logger.warning(f"[learning] 获取 session messages 失败（不影响主流程）: {e}")

        # flush 剩余 stream meta buffer
        await _flush_stream(flush_pending=True)
        # 兜底：正常流程未触发 RunCompletedEvent 时发送最终标记
        if not run_ended and run_id:
            try:
                run_usage = await fetch_session_usage(agent, session_id, session_user_id)
            except Exception as error:
                logger.warning("[%s] fallback usage 获取失败（不影响完成事件）: %s", session_id, error)
            await _send_stream_event(
                client, last_msg.kind, reply_to, run_id,
                StreamEventType.RUN_COMPLETED,
                {"final": True, "usage": run_usage} if run_usage is not None else {"final": True},
                source_message_id=last_msg.id,
            )

    except asyncio.CancelledError as e:
        # CancelledError 是 BaseException 子类，不被 except Exception 捕获。
        # 常见触发路径：session_worker drain+cancel 重新调度、MCP scope 传播等，属于正常流程。
        logger.info(
            f"process_messages 被 CancelledError 中断 "
            f"[session={session_id}, run_id={run_id!r}, msgs={len(msgs)}]",
        )
        # 如果 run_started 已发送，补发 run_completed 闭合前端状态。
        # 在已取消的 task 中任何 await（包括 asyncio.shield）都会被 cancel scope
        # 再次打断，无法可靠执行 async 操作。因此：
        #   1. 同步提取 _stream_buffer 残留内容
        #   2. 创建完全独立的 task（fire-and-forget）来发送补偿事件
        if run_id and not run_ended:
            pending_flushes: list[tuple[StreamEventType, dict]] = []
            if _stream_buffer and _stream_buffer[0] == StreamEventType.CONTENT_DELTA:
                pending_flushes.append((
                    StreamEventType.CONTENT_DELTA,
                    {"delta": _stream_pending_text + str(_stream_buffer[1].get("delta") or "")},
                ))
            else:
                if _stream_pending_text:
                    pending_flushes.append((StreamEventType.CONTENT_DELTA, {"delta": _stream_pending_text}))
                if _stream_buffer:
                    pending_flushes.append(_stream_buffer)
            _stream_buffer = None
            _stream_pending_text = ""

            _interrupted_run_id = run_id
            _interrupted_kind = last_msg.kind
            _interrupted_reply_to = reply_to
            _interrupted_source_id = last_msg.id

            async def _send_interrupted_run_completed() -> None:
                try:
                    for evt_type, data in pending_flushes:
                        await _send_stream_event(
                            client, _interrupted_kind, _interrupted_reply_to,
                            _interrupted_run_id, evt_type, data,
                            source_message_id=_interrupted_source_id,
                        )
                    await _send_stream_event(
                        client, _interrupted_kind, _interrupted_reply_to,
                        _interrupted_run_id,
                        StreamEventType.RUN_COMPLETED, {"final": True, "interrupted": True},
                        source_message_id=_interrupted_source_id,
                    )
                except Exception:
                    logger.warning(
                        f"中断时补发 run_completed 失败 [run_id={_interrupted_run_id}]",
                        exc_info=True,
                    )

            asyncio.create_task(_send_interrupted_run_completed())
        raise  # 必须 re-raise，session_worker 依赖此信号做重建判断
    except Exception as e:
        logger.exception(f"推理失败: {e}")
        await client.send_message(
            SendMessageOptions(kind=last_msg.kind, to=reply_to, content=get_msg("error_occurred", lang, error=e), source_message_id=last_msg.id)
        )
    finally:
        desktop.current.reset(desktop_token)
        if desk:
            await desk.close()
        _current_session_id.reset(_ctx_token)
        current_sources.reset(_source_token)
        current_sabio_client.reset(_client_token)
        for file_path in temporary_media_paths:
            await asyncio.to_thread(Path(file_path).unlink, missing_ok=True)
        # 1. 通知心跳协程停止，并 cancel task（防止 CancelledError 传播时 await 被打断）
        logger.info(f"[typing] stop_event.set() to={reply_to}")
        stop_event.set()
        heartbeat_task.cancel()
        # 2. 等待心跳协程真正退出，避免 cancel 后仍挤入一次 start
        #    用 asyncio.shield 防止外层 CancelledError 打断这个 await
        try:
            await asyncio.shield(heartbeat_task)
        except (asyncio.CancelledError, Exception):
            pass
        # 3. 心跳确认停止后再发送 stop，消除 typing 残留（同步调用，不会被 CancelledError 打断）
        logger.info(f"[typing] send stop to={reply_to}")
        client.send_typing(SendTypingOptions(kind=last_msg.kind, to=reply_to, status="stop"))
