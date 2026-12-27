"""
公共 fixtures — 为所有测试注入最小可用环境变量，避免 import 时 _require_env 报错。
"""
from __future__ import annotations

import os
import pytest

from sabio_client_sdk.protocol import ChatMessage


@pytest.fixture(autouse=True)
def mock_env(monkeypatch):
    """为所有测试注入最小可用环境变量。"""
    envs = {
        "AGNO_TEAMCHAT_SERVER_URL": "http://localhost:3000",
        "AGNO_TEAMCHAT_TOKEN":      "test-token",
        "AGNO_TEAMCHAT_AGENT_ID":   "agent-test",
        "AGNO_TEAMCHAT_AGENT_NAME": "TestAgent",
        "AGNO_API_KEY":             "test-api-key",
        "AGNO_MODEL":               "openai:gpt-4o",
        "AGNO_DB_HOST":             "localhost",
        "AGNO_DB_PORT":             "5432",
        "AGNO_DB_USER":             "test",
        "AGNO_DB_PASSWORD":         "test",
    }
    for k, v in envs.items():
        monkeypatch.setenv(k, v)


# ── 常用消息 fixtures ──────────────────────────────────────

@pytest.fixture
def direct_msg() -> ChatMessage:
    """普通私聊消息。"""
    return ChatMessage(
        id="msg-001",
        kind="direct",
        from_user="user-1",
        from_name="Alice",
        from_kind="person",
        to="agent-test",
        content="Hello agent",
        ts=1700000000,
    )


@pytest.fixture
def group_msg() -> ChatMessage:
    """群聊被 @ 的消息。"""
    return ChatMessage(
        id="msg-002",
        kind="group",
        from_user="user-1",
        from_name="Alice",
        from_kind="person",
        to="group-1",
        content="@agent-test 你好",
        ts=1700000001,
        group_name="Tech Group",
    )


@pytest.fixture
def group_msg_no_mention() -> ChatMessage:
    """群聊未被 @ 的普通消息。"""
    return ChatMessage(
        id="msg-003",
        kind="group",
        from_user="user-2",
        from_name="Bob",
        from_kind="person",
        to="group-1",
        content="大家好",
        ts=1700000002,
        group_name="Tech Group",
    )