"""双成员群聊免 mention 响应规则测试。"""
from types import SimpleNamespace

import pytest
from sabio_client_sdk import ChatMessage

from agent.group_response import clear_group_member_count_cache, should_respond_to_message


@pytest.fixture(autouse=True)
def clear_cache() -> None:
    clear_group_member_count_cache()


def group_message(content: str = "普通群消息") -> ChatMessage:
    return ChatMessage(
        id="msg-1",
        kind="group",
        from_user="person-1",
        from_name="用户",
        from_kind="person",
        to="group-1",
        content=content,
        ts=1,
        group_name="测试群",
    )


class FakeClient:
    def __init__(self, kinds: list[str] | None = None, error: Exception | None = None) -> None:
        self.kinds = kinds or []
        self.error = error

    async def get_group_members(self, _group_id: str):
        if self.error:
            raise self.error
        return [SimpleNamespace(id=f"member-{index}", kind=kind) for index, kind in enumerate(self.kinds)]


@pytest.mark.asyncio
async def test_two_non_system_members_do_not_require_mention() -> None:
    client = FakeClient(["person", "agent", "system"])
    assert await should_respond_to_message(client, group_message(), "agent-1", "Agent") is True


@pytest.mark.asyncio
async def test_more_than_two_non_system_members_still_require_mention() -> None:
    client = FakeClient(["person", "agent", "person"])
    assert await should_respond_to_message(client, group_message(), "agent-1", "Agent") is False


@pytest.mark.asyncio
async def test_explicit_mention_skips_member_lookup() -> None:
    client = FakeClient(error=RuntimeError("must not query"))
    assert await should_respond_to_message(client, group_message("@agent-1 处理一下"), "agent-1", "Agent") is True


@pytest.mark.asyncio
async def test_member_lookup_failure_keeps_original_silent_behavior() -> None:
    client = FakeClient(error=RuntimeError("network error"))
    assert await should_respond_to_message(client, group_message(), "agent-1", "Agent") is False
