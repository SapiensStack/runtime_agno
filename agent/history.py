"""Agno 3 PostgreSQL history operations for a single Sabio runtime."""
from __future__ import annotations

import asyncio
from time import time
from weakref import WeakValueDictionary

from agno.db.postgres import PostgresDb
from agno.run.agent import RunOutput
from agno.session import AgentSession

from agent.usage import invalidate_session_usage

# Idle workers wait outside the lock. Only the active batch, clear or trim holds it.
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def session_lock(session_id: str) -> asyncio.Lock:
    lock = _locks.get(session_id)
    if lock is None:
        lock = _locks[session_id] = asyncio.Lock()
    return lock


async def run_history_write(func, *args):
    # Cancelling to_thread does not stop an in-flight transaction. Wait for it
    # before releasing the session lock to a concurrent /clear.
    pending = asyncio.create_task(asyncio.to_thread(func, *args))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        await pending
        raise


def persist_run(db: PostgresDb, run: RunOutput) -> None:
    session = db.get_session(session_id=run.session_id, runs_limit=1)
    if session is None:
        session = db.upsert_session(AgentSession(
            session_id=run.session_id, agent_id=run.agent_id,
            user_id=run.user_id, created_at=int(time()),
        ))
    if not isinstance(session, AgentSession) or (session.user_id, session.agent_id) != (run.user_id, run.agent_id):
        raise RuntimeError(f"无法确认会话归属: {run.session_id}")

    # v3 upsert_session only saves metadata. The same batch has the same run_id.
    db.upsert_run(run, session_id=run.session_id, user_id=run.user_id)
    if db.get_run(run.run_id) is None:
        raise RuntimeError(f"消息未写入: {run.run_id}")


async def clear_history(db: PostgresDb, session_id: str, user_id: str) -> bool:
    def delete() -> bool:
        deleted = db.delete_session(session_id=session_id, user_id=user_id)
        if not deleted and db.get_session(session_id=session_id, runs_limit=1) is not None:
            raise RuntimeError("无法删除指定用户的会话")
        return deleted

    async with session_lock(session_id):
        deleted = await run_history_write(delete)
        invalidate_session_usage(session_id)
        return deleted
