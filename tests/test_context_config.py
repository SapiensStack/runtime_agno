"""Runtime settings and native Agno context policies."""

import runpy
from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def settings(monkeypatch):
    import config

    for key in (
        "OFFLOAD_TOOL_RESULTS",
        "OFFLOAD_THRESHOLD_CHARS",
        "COMPACTION_ENABLED",
        "COMPACTION_AT_TOKENS",
        "MAX_TOOL_CALLS_FROM_HISTORY",
    ):
        monkeypatch.delenv("AGNO_" + key, raising=False)
    return lambda: runpy.run_path(config.__file__)


@pytest.mark.parametrize(
    "key,value",
    [
        ("OFFLOAD_TOOL_RESULTS", "typo"),
        ("COMPACTION_ENABLED", "maybe"),
        ("OFFLOAD_THRESHOLD_CHARS", "0"),
        ("COMPACTION_AT_TOKENS", "-1"),
        ("MAX_TOOL_CALLS_FROM_HISTORY", "-1"),
    ],
)
def test_invalid_context_config(settings, monkeypatch, key, value):
    monkeypatch.setenv("AGNO_" + key, value)
    with pytest.raises(ValueError, match=key):
        settings()


@pytest.mark.parametrize(
    "enabled,explicit,expected",
    [(False, None, 0), (True, None, 2), (True, "0", 0), (False, "4", 4)],
)
def test_context_defaults(settings, monkeypatch, enabled, explicit, expected):
    if enabled:
        monkeypatch.setenv("AGNO_OFFLOAD_TOOL_RESULTS", "true")
    if explicit:
        monkeypatch.setenv("AGNO_MAX_TOOL_CALLS_FROM_HISTORY", explicit)
    values = settings()
    assert values["MAX_TOOL_CALLS_FROM_HISTORY"] == expected
    assert values["OFFLOAD_THRESHOLD_CHARS"] == 16000
    assert values["COMPACTION_ENABLED"] is False
    assert values["COMPACTION_AT_TOKENS"] is None


@pytest.mark.parametrize(
    "enabled,threshold", [(False, None), (False, 12000), (True, None), (True, 12000)]
)
async def test_builder_context_policy(monkeypatch, enabled, threshold):
    from agno.db.sqlite import SqliteDb

    from agent import builder
    from startup.fetch_config import AgentRuntimeConfig

    monkeypatch.setattr(builder, "_agent", None)
    monkeypatch.setattr(builder, "_agent_base_additional_context", "")
    monkeypatch.setattr(builder, "get_db", lambda: SqliteDb(db_url="sqlite://"))
    monkeypatch.setattr(builder, "build_tool_instances", AsyncMock(return_value=[]))
    monkeypatch.setattr(builder, "OFFLOAD_TOOL_RESULTS", enabled)
    monkeypatch.setattr(builder, "OFFLOAD_THRESHOLD_CHARS", 4096)
    monkeypatch.setattr(builder, "COMPACTION_ENABLED", enabled)
    monkeypatch.setattr(builder, "COMPACTION_AT_TOKENS", threshold)
    agent = await builder.init_agent(AgentRuntimeConfig("role", ["test"], "ctx"))
    assert not agent.add_location_to_context
    assert not agent.search_past_sessions
    assert agent.read_chat_history and agent.read_tool_call_history
    assert not agent.store_history_messages
    assert agent.store_tool_messages
    assert not agent.compress_tool_results
    if enabled:
        assert agent.result_store.threshold_chars == 4096
        if threshold:
            assert agent.compaction.compact_at_tokens == threshold
        else:
            assert agent.compaction is True
    else:
        assert agent.result_store is None
        assert not agent.compaction
