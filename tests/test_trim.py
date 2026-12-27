"""
test_trim.py — Session runs 定时裁剪测试

覆盖 agent/trim.py 中：
  - _trim_session_runs_task（SQL 逻辑、日志、异常容错、间隔）
"""
from __future__ import annotations

import asyncio
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock, patch, call


# ── helpers ────────────────────────────────────────────────────────────────────

def _get_mod():
    import importlib
    if "agent.trim" in sys.modules:
        return sys.modules["agent.trim"]
    return importlib.import_module("agent.trim")


async def _run_trim_once(mod, mock_engine=None, rowcount=0):
    """
    运行一次 _trim_session_runs_task，然后 cancel 掉（避免死循环）。
    返回 (mock_execute_calls, cancel_happened)。
    """
    execute_calls = []

    if mock_engine is None:
        mock_result = MagicMock()
        mock_result.rowcount = rowcount

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__  = MagicMock(return_value=False)
        mock_conn.execute.return_value = mock_result
        mock_conn.execute.side_effect = lambda *a, **kw: (execute_calls.append(a), mock_result)[1]

        mock_engine = MagicMock()
        mock_engine.begin.return_value = mock_conn

    # asyncio.sleep 第一次睡 0（让 trim 跑完），第二次抛 CancelledError（退出循环）
    sleep_call_count = 0

    async def _mock_sleep(seconds):
        nonlocal sleep_call_count
        sleep_call_count += 1
        if sleep_call_count >= 2:
            raise asyncio.CancelledError()

    with patch("sqlalchemy.create_engine", return_value=mock_engine), \
         patch("asyncio.sleep", side_effect=_mock_sleep), \
         patch("asyncio.to_thread", new=AsyncMock(return_value=rowcount)):

        try:
            await mod._trim_session_runs_task()
        except asyncio.CancelledError:
            pass

    return mock_engine, execute_calls


# ── 测试用例 ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_trim_runs_sql_called():
    """正常情况下 SQL UPDATE 被 asyncio.to_thread 调用。"""
    mod = _get_mod()
    to_thread_calls = []

    async def mock_to_thread(func, *args, **kwargs):
        to_thread_calls.append(func)
        return 0  # rowcount=0

    sleep_count = 0

    async def _mock_sleep(s):
        nonlocal sleep_count
        sleep_count += 1
        if sleep_count >= 2:
            raise asyncio.CancelledError()

    with patch("asyncio.to_thread", side_effect=mock_to_thread), \
         patch("asyncio.sleep", side_effect=_mock_sleep), \
         patch("sqlalchemy.create_engine", return_value=MagicMock()):

        try:
            await mod._trim_session_runs_task()
        except asyncio.CancelledError:
            pass

    # asyncio.to_thread 应该被调用了一次（第一轮 trim）
    assert len(to_thread_calls) >= 1


@pytest.mark.asyncio
async def test_trim_runs_logs_affected(caplog):
    """rowcount > 0 时打印裁剪日志。"""
    import logging
    mod = _get_mod()

    sleep_count = 0

    async def _mock_sleep(s):
        nonlocal sleep_count
        sleep_count += 1
        if sleep_count >= 2:
            raise asyncio.CancelledError()

    async def mock_to_thread(func, *args, **kwargs):
        # 模拟 _sync_trim 返回 3 行受影响
        return 3

    with patch("asyncio.to_thread", side_effect=mock_to_thread), \
         patch("asyncio.sleep", side_effect=_mock_sleep), \
         patch("sqlalchemy.create_engine", return_value=MagicMock()), \
         caplog.at_level(logging.INFO, logger="agno-agent"):

        try:
            await mod._trim_session_runs_task()
        except asyncio.CancelledError:
            pass

    assert any("已裁剪" in r.message and "3" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_trim_runs_no_log_when_zero(caplog):
    """rowcount == 0 时不打印裁剪日志。"""
    import logging
    mod = _get_mod()

    sleep_count = 0

    async def _mock_sleep(s):
        nonlocal sleep_count
        sleep_count += 1
        if sleep_count >= 2:
            raise asyncio.CancelledError()

    async def mock_to_thread(func, *args, **kwargs):
        return 0

    with patch("asyncio.to_thread", side_effect=mock_to_thread), \
         patch("asyncio.sleep", side_effect=_mock_sleep), \
         patch("sqlalchemy.create_engine", return_value=MagicMock()), \
         caplog.at_level(logging.INFO, logger="agno-agent"):

        try:
            await mod._trim_session_runs_task()
        except asyncio.CancelledError:
            pass

    # "已裁剪" 才是真正的裁剪日志，"裁剪任务已启动" 不算
    assert not any("已裁剪" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_trim_runs_exception_does_not_crash():
    """asyncio.to_thread 抛异常时任务不崩溃，继续到下一轮（睡眠后再试）。"""
    mod = _get_mod()

    call_count = 0
    sleep_count = 0

    async def mock_to_thread(func, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        raise RuntimeError("DB 挂了")

    async def _mock_sleep(s):
        nonlocal sleep_count
        sleep_count += 1
        if sleep_count >= 2:
            raise asyncio.CancelledError()

    with patch("asyncio.to_thread", side_effect=mock_to_thread), \
         patch("asyncio.sleep", side_effect=_mock_sleep), \
         patch("sqlalchemy.create_engine", return_value=MagicMock()):

        try:
            await mod._trim_session_runs_task()
        except asyncio.CancelledError:
            pass
        # 不应有其他异常

    # to_thread 被调用了一次，sleep 被调用了（异常后仍能继续到 sleep）
    assert call_count >= 1
    assert sleep_count >= 1


@pytest.mark.asyncio
async def test_trim_runs_interval():
    """每次 trim 后等待 _RUNS_TRIM_INTERVAL 秒。"""
    mod = _get_mod()

    sleep_args = []
    sleep_count = 0

    async def _capture_sleep(s):
        nonlocal sleep_count
        sleep_args.append(s)
        sleep_count += 1
        if sleep_count >= 2:
            raise asyncio.CancelledError()

    async def mock_to_thread(func, *args, **kwargs):
        return 0

    with patch("asyncio.to_thread", side_effect=mock_to_thread), \
         patch("asyncio.sleep", side_effect=_capture_sleep), \
         patch("sqlalchemy.create_engine", return_value=MagicMock()):

        try:
            await mod._trim_session_runs_task()
        except asyncio.CancelledError:
            pass

    # sleep 传入的参数应等于 _RUNS_TRIM_INTERVAL
    assert len(sleep_args) >= 1
    assert sleep_args[0] == mod._RUNS_TRIM_INTERVAL