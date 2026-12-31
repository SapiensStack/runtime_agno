"""双成员群聊免 mention 响应规则测试。"""
import ast
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sabio_client_sdk import ChatMessage, SendMessageOptions, append_sabio_meta, build_sabio_meta, strip_sabio_meta

from agent.group_response import clear_group_member_count_cache, get_group_member_version, should_respond_to_message


@pytest.fixture(autouse=True)
def clear_cache() -> None:
    clear_group_member_count_cache()


def group_message() -> ChatMessage:
    return ChatMessage(
        id="msg-1",
        kind="group",
        from_user="person-1",
        from_name="用户",
        from_kind="person",
        to="group-1",
        content="普通群消息",
        ts=1,
        group_name="测试群",
    )



async def respond(msg, get_members):
    client = SimpleNamespace(get_group_members=get_members)
    return await should_respond_to_message(client, msg, "agent-1", "Agent")


def create_members(count: int = 2):
    members = [SimpleNamespace(id="person-1", kind="person"), SimpleNamespace(id="agent-1", kind="agent")]
    if count == 3:
        members.append(SimpleNamespace(id="person-2", kind="person"))
    return members


def versioned_message(members, *, group_id="group-1") -> ChatMessage:
    msg = group_message()
    msg.content = append_sabio_meta(msg.content, build_sabio_meta("group-members", {
        "groupId": group_id, "memberVersion": get_group_member_version(members),
    }))
    return msg


def test_member_version_matches_typescript_utf8_protocol() -> None:
    members = create_members() + [SimpleNamespace(id="用户😀", kind="system")]
    assert get_group_member_version(members) == "33e6e102861c4d01edd303afd5e7bb08c51608003ad2918d38f76a56d9fd9ded"
    assert get_group_member_version(members) == get_group_member_version(list(reversed(members)))


@pytest.mark.parametrize("content", ["@person-1 请看一下", "普通群消息"])
def test_new_member_version_refreshes_two_member_cache_immediately(content: str) -> None:
    async def scenario():
        members = create_members()
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            return members.copy()

        assert await respond(versioned_message(members), get_members)
        members.append(SimpleNamespace(id="person-2", kind="person"))
        msg = versioned_message(members)
        msg.from_user = "person-2"
        msg.content = msg.content.replace("普通群消息", content)
        assert not await respond(msg, get_members)
        assert not await respond(msg, get_members)
        assert queries == 2

    asyncio.run(scenario())


def test_same_version_concurrent_messages_share_one_member_query() -> None:
    async def scenario():
        members = create_members()
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            await asyncio.sleep(0)
            return members

        results = await asyncio.gather(*[
            respond(versioned_message(members), get_members)
            for _ in range(10)
        ])
        assert all(results)
        assert queries == 1

    asyncio.run(scenario())


def test_failed_refresh_does_not_reuse_old_two_member_count_and_can_retry() -> None:
    async def scenario():
        members = create_members()
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            if queries == 2:
                raise RuntimeError("network error")
            return members.copy()

        assert await respond(versioned_message(members), get_members)
        members.append(SimpleNamespace(id="person-2", kind="person"))
        assert not await respond(versioned_message(members), get_members)
        assert not await respond(versioned_message(members), get_members)
        assert queries == 3

    asyncio.run(scenario())


def test_old_message_does_not_stamp_fetched_snapshot_with_an_old_version() -> None:
    async def scenario():
        old_members = create_members()
        members = create_members(3)
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            return members

        assert not await respond(versioned_message(members), get_members)
        assert not await respond(versioned_message(old_members), get_members)
        assert not await respond(versioned_message(members), get_members)
        assert queries == 2

    asyncio.run(scenario())


def test_snapshot_mismatch_never_enables_unmentioned_reply() -> None:
    async def get_members(_group_id):
        return create_members()

    assert not asyncio.run(respond(versioned_message(create_members(3)), get_members))


@pytest.mark.parametrize("invalid", ["wrong-group", "bad-version", "duplicate"])
def test_invalid_member_meta_does_not_enable_reply(invalid: str) -> None:
    msg = versioned_message(create_members(), group_id="wrong" if invalid == "wrong-group" else "group-1")
    if invalid == "bad-version":
        msg.content = msg.content.replace(get_group_member_version(create_members()), "fake")
    if invalid == "duplicate":
        msg.content += "\n" + build_sabio_meta("group-members", {"groupId": "group-1"})

    async def get_members(_group_id):
        raise AssertionError("invalid Meta must not trigger a query")

    assert not asyncio.run(respond(msg, get_members))


def test_messages_without_version_keep_legacy_five_second_cache() -> None:
    async def scenario():
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            return create_members()

        assert await respond(group_message(), get_members)
        assert await respond(group_message(), get_members)
        assert queries == 1

    asyncio.run(scenario())


def test_removed_member_version_refreshes_cache_and_restores_two_member_reply() -> None:
    async def scenario():
        members = create_members(3)
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            return members.copy()

        assert not await respond(versioned_message(members), get_members)
        members.pop()
        assert await respond(versioned_message(members), get_members)
        assert queries == 2

    asyncio.run(scenario())


def test_expired_cache_refreshes_even_when_message_version_is_unchanged(monkeypatch) -> None:
    async def scenario():
        members = create_members()
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            return members

        monkeypatch.setattr("agent.group_response._CACHE_TTL_SECONDS", 0)
        assert await respond(versioned_message(members), get_members)
        assert await respond(versioned_message(members), get_members)
        assert queries == 2

    asyncio.run(scenario())


def test_new_version_waits_for_inflight_old_snapshot_then_refreshes() -> None:
    async def scenario():
        members = create_members()
        started = asyncio.Event()
        release = asyncio.Event()
        queries = 0

        async def get_members(_group_id):
            nonlocal queries
            queries += 1
            snapshot = members.copy()
            if queries == 1:
                started.set()
                await release.wait()
            return snapshot

        first = asyncio.create_task(respond(versioned_message(members), get_members))
        await started.wait()
        members.append(SimpleNamespace(id="person-2", kind="person"))
        second = asyncio.create_task(respond(versioned_message(members), get_members))
        release.set()
        assert await asyncio.gather(first, second) == [True, False]
        assert not await respond(versioned_message(members), get_members)
        assert queries == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("direct", [False, True])
def test_direct_and_explicit_mention_ignore_invalid_member_meta(direct: bool) -> None:
    msg = versioned_message(create_members(), group_id="wrong")
    if direct:
        msg.kind = "direct"
    else:
        msg.content = "@agent-1 " + msg.content

    async def get_members(_group_id):
        raise AssertionError("explicit mention and direct messages must not query members")

    assert asyncio.run(respond(msg, get_members))


@pytest.mark.parametrize("command, expected_reply", [("/reset", "reset_no_task"), ("/clear", "clear_done")])
@pytest.mark.parametrize("mentioned", [False, True])
def test_group_member_meta_preserves_command_dispatch(command: str, expected_reply: str, mentioned: bool) -> None:
    source_path = Path(__file__).resolve().parents[1] / "agno_agent.py"
    tree = ast.parse(source_path.read_text())
    handler = next(node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == "handle")
    handler.decorator_list = []
    client = SimpleNamespace(
        get_group_members=AsyncMock(return_value=create_members()),
        send_message=AsyncMock(),
    )
    enqueue = AsyncMock()
    clear_history = AsyncMock(return_value=True)
    namespace = {
        "ChatMessage": ChatMessage,
        "SendMessageOptions": SendMessageOptions,
        "is_marker": lambda _: False,
        "should_respond_to_message": should_respond_to_message,
        "AGENT_ID": "agent-1",
        "AGENT_NAME": "Agent",
        "logger": logging.getLogger(__name__),
        "client": client,
        "strip_sabio_meta": strip_sabio_meta,
        "get_session_task": lambda _: None,
        "get_active_run_id": lambda _: None,
        "get_msg": lambda key, *_args, **_kwargs: key,
        "runtime_config": SimpleNamespace(lang="zh"),
        "clear_session": clear_history,
        "enqueue_message": enqueue,
    }
    exec(compile(ast.Module(body=[handler], type_ignores=[]), str(source_path), "exec"), namespace)
    msg = versioned_message(create_members())
    prefix = "@agent-1 " if mentioned else ""
    msg.content = msg.content.replace("普通群消息", prefix + command)
    asyncio.run(namespace["handle"](msg))
    client.send_message.assert_awaited_once()
    reply = client.send_message.await_args.args[0]
    assert reply.content == expected_reply
    assert reply.to == msg.to
    enqueue.assert_not_awaited()
    if command == "/clear":
        clear_history.assert_awaited_once_with("group:group-1", "group-1", client)
    else:
        clear_history.assert_not_awaited()
    assert "sabio://group-members/v1" in msg.content
