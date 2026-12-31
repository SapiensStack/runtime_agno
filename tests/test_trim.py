"""Agno 3 history retention and background scheduling."""
import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.parametrize("count", [0, 1, 2, 3, 7])
async def test_trim_keeps_latest(monkeypatch, count):
    from agent import trim
    monkeypatch.setattr(trim, "RUNS_TRIM_KEEP", 2)
    monkeypatch.setattr(trim, "_PAGE_SIZE", 2)
    db = MagicMock()
    owner = {"session_id": "direct:u", "user_id": "u", "agent_id": trim.AGENT_ID}
    db.get_sessions.return_value = ([owner], 1)
    rows = [dict(**owner, run_id=str(i)) for i in range(count)]
    db.get_runs.side_effect = lambda **kw: (rows[:kw["limit"]], len(rows))
    db.delete_runs.side_effect = lambda ids: rows.__delitem__(slice(len(ids)))
    async with trim.session_lock("direct:u"):
        assert await trim.trim_once(db) == 0
        db.delete_runs.assert_not_called()
    assert await trim.trim_once(db) == max(0, count - 2)
    assert [r["run_id"] for r in rows] == [str(i) for i in range(count)][-2:]
    assert await trim.trim_once(db) == 0


@pytest.mark.parametrize("result", [0, 3, RuntimeError("db failure")])
async def test_trim_schedule(monkeypatch, caplog, result):
    from agent import trim
    caplog.set_level(logging.INFO, logger=trim.__name__)
    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(trim.asyncio, "sleep", sleep)
    monkeypatch.setattr(trim, "get_db", MagicMock())
    monkeypatch.setattr(trim, "trim_once", AsyncMock(side_effect=[result]))
    with pytest.raises(asyncio.CancelledError):
        await trim._trim_session_runs_task()
    sleep.assert_awaited_once_with(trim.RUNS_TRIM_INTERVAL)
    assert ("已裁剪 3" in caplog.text) == (result == 3)
    assert ("裁剪失败" in caplog.text) == isinstance(result, Exception)


async def test_trim_opt_in(monkeypatch):
    from agent import trim
    monkeypatch.setattr(trim, "RUNS_TRIM_ENABLED", False)
    assert trim.start_task() is None
    monkeypatch.setattr(trim, "RUNS_TRIM_ENABLED", True)
    task = trim.start_task()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.setattr(trim, "RUNS_TRIM_INTERVAL", 0)
    with pytest.raises(ValueError):
        trim.start_task()


@pytest.mark.parametrize("value,enabled", [(None, False), ("false", False), ("true", True)])
def test_trim_environment(monkeypatch, value, enabled):
    import runpy

    import config

    if value is None:
        monkeypatch.delenv("AGNO_RUNS_TRIM_ENABLED", raising=False)
    else:
        monkeypatch.setenv("AGNO_RUNS_TRIM_ENABLED", value)
    assert runpy.run_path(config.__file__)["RUNS_TRIM_ENABLED"] is enabled
