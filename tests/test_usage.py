"""Agno 会话 usage 采集测试。"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agno.metrics import RunMetrics
from agno.run.agent import RunOutput

from agent.usage import (
    build_usage_snapshot,
    cache_session_usage,
    clear_cached_session_usage,
    fetch_session_usage,
    get_cached_session_usage,
)


@pytest.fixture(autouse=True)
def clear_usage_cache() -> None:
    """隔离不同测试间的进程级 usage 缓存。"""
    clear_cached_session_usage()


def test_cache_session_usage_normalizes_metrics() -> None:
    """RunMetrics 应转换为稳定字段，并返回缓存副本。"""
    metrics = RunMetrics(
        input_tokens=1200,
        output_tokens=300,
        total_tokens=1500,
        cache_read_tokens=100,
        reasoning_tokens=50,
        cost=0.012,
    )

    usage = cache_session_usage("direct:user-1", metrics)

    assert usage == {
        "inputTokens": 1200,
        "outputTokens": 300,
        "totalTokens": 1500,
        "cacheReadTokens": 100,
        "cacheWriteTokens": 0,
        "reasoningTokens": 50,
        "contextWindowUsedTokens": 1500,
        "contextWindowUsedTokensEstimated": True,
        "totalCostUsd": 0.012,
    }
    usage["inputTokens"] = 0
    assert get_cached_session_usage("direct:user-1")["inputTokens"] == 1200


def test_build_usage_snapshot_rejects_unknown_objects() -> None:
    """未知指标对象不应被隐式转换成伪造 token 数。"""
    assert build_usage_snapshot(object()) is None


@pytest.mark.asyncio
async def test_fetch_session_usage_refreshes_latest_run() -> None:
    """主动查询应读取持久化会话最后一个 Agent RunOutput。"""
    metrics = RunMetrics(input_tokens=2000, output_tokens=400, total_tokens=2400)
    session = SimpleNamespace(runs=[RunOutput(run_id="run-1", metrics=metrics)])
    agent = SimpleNamespace(aget_session=AsyncMock(return_value=session))

    usage = await fetch_session_usage(agent, "group:group-1", "group-1")

    assert usage is not None
    assert usage["contextWindowUsedTokens"] == 2400
    agent.aget_session.assert_awaited_once_with(
        session_id="group:group-1",
        user_id="group-1",
    )
