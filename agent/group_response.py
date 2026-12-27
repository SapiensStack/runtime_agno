"""群聊响应判定：双成员群无需 mention，多成员群保持原规则。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from typing import Awaitable, Callable, Protocol

from sabio_client_sdk import ChatMessage, TeamchatClient, parse_sabio_meta

_CACHE_TTL_SECONDS = 5.0
_group_member_count_cache: dict[str, tuple[float, int, str]] = {}
_group_member_locks: dict[str, asyncio.Lock] = {}
logger = logging.getLogger(__name__)


class GroupMember(Protocol):
    id: str
    kind: str


def get_group_member_version(members: list[GroupMember]) -> str:
    """用成员 ID/type 快照生成跨语言稳定指纹；不表示递增序号。"""
    identities = sorted((member.id.encode().hex(), member.kind.encode().hex()) for member in members)
    serialized = json.dumps(identities, separators=(",", ":"))
    return hashlib.sha256(serialized.encode()).hexdigest()


def _message_member_version(msg: ChatMessage) -> str | None:
    metas = [meta for meta in parse_sabio_meta(str(msg.content)) if meta.namespace == "group-members"]
    if not metas:
        return None
    if len(metas) != 1:
        return "invalid"
    meta = metas[0]
    version = meta.fields.get("memberVersion", "")
    if meta.version != 1 or meta.fields.get("groupId") != msg.to or not re.fullmatch(r"[0-9a-f]{64}", version):
        return "invalid"
    return version


async def should_respond_to_message(
    client: TeamchatClient,
    msg: ChatMessage,
    agent_id: str,
    agent_name: str,
) -> bool:
    """判断消息是否应触发回复；成员查询失败时保持原 mention 规则。"""
    is_direct = msg.is_direct()
    is_mentioned = False if is_direct else msg.mentions_me(agent_id, agent_name)
    if is_direct or is_mentioned:
        logger.info(
            "[group-response] 响应判定 message_id=%s kind=%s group_id=%s direct=%s mentioned=%s decision=true reason=%s",
            msg.id,
            msg.kind,
            None if is_direct else msg.to,
            is_direct,
            is_mentioned,
            "direct" if is_direct else "mentioned",
        )
        return True

    async with _group_member_locks.setdefault(msg.to, asyncio.Lock()):
        return await _resolve_unmentioned_message(msg, client.get_group_members)


async def _resolve_unmentioned_message(
    msg: ChatMessage,
    get_group_members: Callable[[str], Awaitable[list[GroupMember]]],
) -> bool:
    version = _message_member_version(msg)
    if version == "invalid":
        return False
    now = time.monotonic()
    cached = _group_member_count_cache.get(msg.to)
    if cached and cached[0] > now and (version is None or cached[2] == version):
        count = cached[1]
        should_respond = count == 2
        logger.info(
            "[group-response] 成员数缓存命中 group_id=%s non_system_count=%s ttl_remaining=%.2fs",
            msg.to,
            count,
            cached[0] - now,
        )
        logger.info(
            "[group-response] 响应判定 message_id=%s kind=group group_id=%s direct=false mentioned=false non_system_count=%s decision=%s reason=%s",
            msg.id,
            msg.to,
            count,
            str(should_respond).lower(),
            "two-member-group-cache" if should_respond else "mention-required-cache",
        )
        return should_respond

    try:
        logger.info("[group-response] 查询群成员 group_id=%s", msg.to)
        members = await get_group_members(msg.to)
    except Exception as exc:
        logger.info(
            "[group-response] 查询群成员失败，保持 mention 规则 group_id=%s message_id=%s error=%r",
            msg.to,
            msg.id,
            exc,
        )
        return False

    count = sum(member.kind != "system" for member in members)
    logger.info(
        "[group-response] 群成员查询完成 group_id=%s members=%s",
        msg.to,
        [
            {
                "id": getattr(member, "id", None),
                "name": getattr(member, "name", None),
                "kind": member.kind,
            }
            for member in members
        ],
    )
    snapshot_version = get_group_member_version(members)
    _group_member_count_cache[msg.to] = (time.monotonic() + _CACHE_TTL_SECONDS, count, snapshot_version)
    version_matches = version is None or version == snapshot_version
    should_respond = count == 2 and version_matches
    logger.info(
        "[group-response] 响应判定 message_id=%s kind=group group_id=%s direct=false mentioned=false non_system_count=%s decision=%s reason=%s",
        msg.id,
        msg.to,
        count,
        str(should_respond).lower(),
        "member-version-mismatch" if not version_matches else "two-member-group" if should_respond else "mention-required",
    )
    return should_respond


def clear_group_member_count_cache() -> None:
    """清空成员数缓存，供测试和运行时重连场景使用。"""
    _group_member_count_cache.clear()
    _group_member_locks.clear()
