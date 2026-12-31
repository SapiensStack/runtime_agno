"""定时裁剪 Agno 3 独立存储的 Run。"""
from __future__ import annotations

import asyncio
import logging

from agno.db.postgres import PostgresDb

from agent.builder import get_db
from agent.history import run_history_write, session_lock
from config import AGENT_ID, RUNS_TRIM_ENABLED, RUNS_TRIM_INTERVAL, RUNS_TRIM_KEEP

logger = logging.getLogger(__name__)
_PAGE_SIZE = 100


def _trim_session(db: PostgresDb, session_id: str, user_id: str) -> int:
    # Read the oldest page again after each deletion so offsets never skip rows.
    removed = 0
    while True:
        rows, total = db.get_runs(
            session_id=session_id, user_id=user_id, agent_id=AGENT_ID,
            sort_by="run_index", sort_order="asc", limit=_PAGE_SIZE, deserialize=False,
        )
        excess = total - RUNS_TRIM_KEEP
        if excess <= 0:
            return removed
        ids = [row["run_id"] for row in rows[:excess]]
        if not ids or any(row["session_id"] != session_id or row["user_id"] != user_id
                          or row["agent_id"] != AGENT_ID for row in rows):
            raise RuntimeError(f"裁剪候选记录归属异常: {session_id}")
        db.delete_runs(ids)
        _, remaining = db.get_runs(
            session_id=session_id, user_id=user_id, agent_id=AGENT_ID, limit=1, deserialize=False,
        )
        if remaining != total - len(ids):
            raise RuntimeError(f"裁剪后数量未通过校验: {session_id}")
        removed += len(ids)


async def trim_once(db: PostgresDb) -> int:
    if RUNS_TRIM_KEEP < 1:
        raise ValueError("AGNO_RUNS_TRIM_KEEP 必须为正整数")
    page = 1
    removed = 0
    while True:
        sessions, total = await asyncio.to_thread(
            db.get_sessions, component_id=AGENT_ID, include_runs=False, deserialize=False,
            limit=_PAGE_SIZE, page=page, sort_by="session_id", sort_order="asc",
        )
        for session in sessions:
            sid = session["session_id"]
            lock = session_lock(sid)
            if lock.locked() or session["agent_id"] != AGENT_ID or not session["user_id"]:
                continue
            async with lock:
                removed += await run_history_write(_trim_session, db, sid, session["user_id"])
        if page * _PAGE_SIZE >= total:
            return removed
        page += 1


async def _trim_session_runs_task() -> None:
    while True:
        try:
            removed = await trim_once(get_db())
            if removed:
                logger.info("[trim_runs] 已裁剪 %d 条运行记录", removed)
        except Exception:
            logger.exception("[trim_runs] 裁剪失败")
        await asyncio.sleep(RUNS_TRIM_INTERVAL)


def start_task() -> asyncio.Task | None:
    if not RUNS_TRIM_ENABLED:
        return None
    if RUNS_TRIM_INTERVAL < 1 or RUNS_TRIM_KEEP < 1:
        raise ValueError("AGNO_RUNS_TRIM_INTERVAL 和 AGNO_RUNS_TRIM_KEEP 必须为正整数")
    return asyncio.create_task(_trim_session_runs_task())
