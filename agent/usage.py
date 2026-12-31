"""Agno 会话 usage 快照采集与查询。"""
from __future__ import annotations

from collections import OrderedDict
from numbers import Real
from typing import Any

from agno.metrics import RunMetrics
from agno.run.agent import RunOutput

_MAX_CACHED_SESSIONS = 1000
_session_usage: OrderedDict[str, dict[str, Any]] = OrderedDict()


def _metric_value(metrics: object, name: str, default: Any = 0) -> Any:
    """兼容 Agno 指标对象和数据库反序列化后的字典。"""
    if isinstance(metrics, dict):
        return metrics.get(name, default)
    return getattr(metrics, name, default)


def _numeric_value(value: object, default: int = 0) -> int:
    """只接受真实数值，避免 MagicMock 等对象被隐式转换为 token 数。"""
    if isinstance(value, Real) and not isinstance(value, bool):
        return int(value)
    return default


def build_usage_snapshot(metrics: object) -> dict[str, Any] | None:
    """将 Agno RunMetrics 转为稳定的运行时 usage 字典。"""
    if not isinstance(metrics, (RunMetrics, dict)):
        return None

    input_tokens = _numeric_value(_metric_value(metrics, "input_tokens"))
    output_tokens = _numeric_value(_metric_value(metrics, "output_tokens"))
    total_tokens = _numeric_value(_metric_value(metrics, "total_tokens"))
    if total_tokens <= 0:
        total_tokens = input_tokens + output_tokens

    snapshot: dict[str, Any] = {
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "totalTokens": total_tokens,
        "cacheReadTokens": _numeric_value(_metric_value(metrics, "cache_read_tokens")),
        "cacheWriteTokens": _numeric_value(_metric_value(metrics, "cache_write_tokens")),
        "reasoningTokens": _numeric_value(_metric_value(metrics, "reasoning_tokens")),
        "contextWindowUsedTokens": total_tokens,
        "contextWindowUsedTokensEstimated": True,
    }
    cost = _metric_value(metrics, "cost", None)
    if isinstance(cost, Real) and not isinstance(cost, bool):
        snapshot["totalCostUsd"] = float(cost)
    return snapshot


def cache_session_usage(session_id: str, metrics: object) -> dict[str, Any] | None:
    """缓存会话最新一轮 usage，并以 LRU 限制常驻内存。"""
    snapshot = build_usage_snapshot(metrics)
    if not session_id or snapshot is None:
        return None
    _session_usage[session_id] = snapshot
    _session_usage.move_to_end(session_id)
    while len(_session_usage) > _MAX_CACHED_SESSIONS:
        _session_usage.popitem(last=False)
    return dict(snapshot)


def get_cached_session_usage(session_id: str) -> dict[str, Any] | None:
    """返回会话最新 usage 的副本；尚未采集时返回 None。"""
    usage = _session_usage.get(session_id)
    if usage is None:
        return None
    _session_usage.move_to_end(session_id)
    return dict(usage)


async def fetch_session_usage(agent: Any, session_id: str, user_id: str) -> dict[str, Any] | None:
    """从 Agno 持久化会话读取最后一个 RunOutput，并刷新 usage 缓存。"""
    session = await agent.aget_session(session_id=session_id, user_id=user_id)
    if session is None or not session.runs:
        return None
    latest_run = next(
        (run for run in reversed(session.runs) if isinstance(run, RunOutput)),
        None,
    )
    if latest_run is None:
        return None
    return cache_session_usage(session_id, latest_run.metrics)


def clear_cached_session_usage() -> None:
    """清空 usage 缓存，主要供测试和运行时重置使用。"""
    _session_usage.clear()


def invalidate_session_usage(session_id: str) -> None:
    _session_usage.pop(session_id, None)
