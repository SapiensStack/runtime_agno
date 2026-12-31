"""The integration case owns only its randomly named PostgreSQL database."""
import asyncio
import os
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from agno.db.postgres import PostgresDb
from agno.run.agent import RunOutput
from agno.session import AgentSession


async def test_write_failure_propagates_and_retry_reuses_id(monkeypatch, direct_msg):
    from agent import process
    agent = MagicMock(id="agent-test")
    agent.name = "test"
    agent.db.get_session.return_value = AgentSession(
        session_id="direct:user-1", user_id="user-1", agent_id=agent.id)
    monkeypatch.setattr(process, "get_agent", lambda: agent)
    agent.db.upsert_run.side_effect = [RuntimeError("write failed"), None]
    with pytest.raises(RuntimeError, match="write failed"):
        await process.record_messages([direct_msg])
    await process.record_messages([direct_msg])
    first, second = agent.db.upsert_run.call_args_list
    assert first.args[0].run_id == second.args[0].run_id


async def test_wrong_owner_cannot_write_or_clear():
    from agent.history import clear_history, persist_run
    db = MagicMock()
    db.get_session.return_value = AgentSession(session_id="s", user_id="other", agent_id="a")
    db.delete_session.return_value = False
    with pytest.raises(RuntimeError, match="归属"):
        persist_run(db, RunOutput(session_id="s", user_id="u", agent_id="a"))
    db.upsert_run.assert_not_called()
    with pytest.raises(RuntimeError, match="删除"):
        await clear_history(db, "s", "u")


async def test_cancel_waits_for_pending_write():
    from threading import Event

    from agent.history import run_history_write
    entered, release = Event(), Event()

    def write():
        entered.set()
        release.wait(3)

    task = asyncio.create_task(run_history_write(write))
    assert await asyncio.to_thread(entered.wait, 2)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.fixture
def history_database():
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from agent import builder

    if not (url := os.getenv("AGNO_TEST_POSTGRES_URL")):
        pytest.skip("requires AGNO_TEST_POSTGRES_URL")
    admin = make_url(url).set(drivername="postgresql+psycopg", database="postgres")
    name = "test_agno_" + uuid4().hex
    db_url = admin.set(database=name)
    engine = create_engine(admin, isolation_level="AUTOCOMMIT")
    databases = []
    try:
        with engine.connect() as conn:
            exists = text("SELECT 1 FROM pg_database WHERE datname = :name")
            if conn.scalar(exists, {"name": name}):
                pytest.fail("Refusing to reuse an existing database")
        builder.ensure_database(db_url)
        try:
            builder.ensure_database(db_url)

            def open_db():
                db = PostgresDb(db_url=db_url)
                databases.append(db)
                return db

            yield open_db
        finally:
            for db in databases:
                db.db_engine.dispose()
            with engine.connect() as conn:
                # Only the generated identifier is used here, never the URL's database.
                conn.exec_driver_sql(f'DROP DATABASE "{name}"')
                assert conn.scalar(exists, {"name": name}) is None
    finally:
        engine.dispose()


async def test_fresh_postgres_history(monkeypatch, group_msg_no_mention, history_database):
    from agent import process, trim
    from agent.history import clear_history

    agent = MagicMock(id=trim.AGENT_ID)
    agent.name = "history"
    monkeypatch.setattr(process, "get_agent", lambda: agent)
    monkeypatch.setattr(trim, "RUNS_TRIM_KEEP", 2)
    monkeypatch.setattr(trim, "_PAGE_SIZE", 1)
    msg = group_msg_no_mention
    sid = "group:" + msg.to
    db = agent.db = history_database()
    assert await trim.trim_once(db) == 0
    for n in (0, 1, 2, 2):
        msg.id = f"msg-{n}"
        await process.record_messages([msg])
    db.db_engine.dispose()
    db = agent.db = history_database()
    session = db.get_session(session_id=sid, user_id=msg.to)
    assert len(session.runs) == 3
    ids = [run.run_id for run in session.runs]
    assert await trim.trim_once(db) == 1
    assert [run.run_id for run in db.get_runs(session_id=sid)] == ids[1:]
    msg.id = "msg-3"
    await process.record_messages([msg])
    assert await trim.trim_once(db) == 1
    assert db.get_session(session_id=sid).runs[0].run_id == ids[2]
    assert await clear_history(db, sid, msg.to)
    assert not await clear_history(db, sid, msg.to)
    assert db.get_session(session_id=sid) is None
    assert db.get_runs(session_id=sid) == []
    await process.record_messages([msg])
    assert len(db.get_session(session_id=sid).runs) == 1


async def test_history_beyond_old_limit(monkeypatch, group_msg_no_mention, history_database):
    from agent import process, trim
    agent = MagicMock(id=trim.AGENT_ID, db=history_database())
    agent.name = "history"
    monkeypatch.setattr(process, "get_agent", lambda: agent)
    monkeypatch.setattr(trim, "RUNS_TRIM_ENABLED", False)
    msg = group_msg_no_mention
    for n in range(35):
        msg.id = f"silent-{n}"
        await process.record_messages([msg])
    assert trim.start_task() is None
    assert len(history_database().get_session(session_id="group:" + msg.to).runs) == 35
