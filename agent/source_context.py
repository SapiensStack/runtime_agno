from __future__ import annotations

import base64
import json
import logging
from urllib.parse import quote

from sabio_client_sdk import TeamchatClient

logger = logging.getLogger(__name__)


async def fetch_source_contexts(client: TeamchatClient | None, sources: dict[str, str]) -> list[dict]:
    if not sources or client is None:
        return []
    contexts = []
    for user_id, message_id in tuple(sources.items()):
        try:
            member = await client.http_client.get(
                f"/api/users/{quote(user_id, safe='')}/mcp-context",
                timeout=5.0, follow_redirects=False,
            )
            if member["user"]["id"] != user_id:
                raise ValueError("Source member mismatch")
            contexts.append({
                "messageId": message_id,
                "user": member["user"],
                "credentials": member["credentials"],
                "channelBindings": member["channelBindings"],
            })
        except Exception:
            logger.warning("Member MCP context unavailable; continuing without this source")
    return contexts


def encode_source_contexts(contexts: list[dict]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(contexts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
