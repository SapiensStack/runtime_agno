import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest


class Channel:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.sent = asyncio.Queue()

    async def send(self, text):
        await self.sent.put(json.loads(text))

    def __aiter__(self):
        return self

    async def __anext__(self):
        cmd = await self.inbox.get()
        if cmd is None:
            raise StopAsyncIteration
        return json.dumps(cmd)

    async def request(self, op, epoch):
        await self.inbox.put({"op": op, "epoch": epoch})
        return await asyncio.wait_for(self.sent.get(), 1)


async def test_handoff_waits_for_active_action_and_discards_queued_click():
    from agent.desktop import Desktop

    d = Desktop()
    d.may_control = True
    d.worker = MagicMock()
    d.worker.returncode = None
    d.worker.stdin.drain = AsyncMock()
    d.worker.stdout.readline = AsyncMock(return_value=b'{"text":"already submitted"}')
    d.ws = Channel()
    reader = asyncio.create_task(d.listen())
    async with d.action:
        take = asyncio.create_task(d.ws.request("take", 1))
        await asyncio.sleep(0)
        assert not take.done()
    assert await take == {"mode": "control", "epoch": 1}
    result = await asyncio.wait_for(d.execute("click", "#submit", ""), 1)
    assert json.loads(result)["code"] == "DESKTOP_HUMAN_CONTROL"
    assert (await d.ws.request("detach", 2))["mode"] == "paused"
    await d.ws.inbox.put({"op": "release", "epoch": 1})
    assert (await d.ws.request("view", 3))["mode"] == "paused"
    d.worker.stdin.write.assert_not_called()
    await d.ws.request("take", 4)
    await d.ws.request("release", 5)
    await d.execute("tab-list", "", "")
    assert json.loads(d.worker.stdin.write.call_args.args[0])["action"] == "tab-list"
    assert d.recheck
    assert "already submitted" in await d.execute("click", "#submit", "")
    assert json.loads(d.worker.stdin.write.call_args.args[0])["action"] == "inspect"
    await d.ws.inbox.put(None)
    await reader
    assert d.closed


async def test_assistance_does_not_resume_on_disconnect():
    from agent.desktop import Desktop

    d = Desktop()
    d.ws = Channel()
    d.may_control = True
    reader = asyncio.create_task(d.listen())
    wait = asyncio.create_task(d.execute("assist", "", ""))
    assert await asyncio.wait_for(d.ws.sent.get(), 1) == {"assist": True}
    await d.ws.inbox.put(None)
    await reader
    with pytest.raises(RuntimeError, match="disconnected"):
        await wait


async def test_desktop_tools_require_direct_task():
    from agent import desktop

    with pytest.raises(RuntimeError, match="direct task"):
        await desktop.desktop_browser("open")
    with pytest.raises(RuntimeError, match="direct task"):
        await desktop.desktop_app("list")
    with pytest.raises(RuntimeError, match="direct task"):
        await desktop.desktop_gui("screenshot")


async def test_worker_timeout_does_not_grant_pending_takeover():
    from agent.desktop import Desktop

    d = Desktop()
    d.may_control = True
    d.ws = Channel()
    started = asyncio.Event()
    fail = asyncio.Event()

    async def timed_out(*_):
        started.set()
        await fail.wait()
        raise TimeoutError

    d._command = timed_out
    reader = asyncio.create_task(d.listen())
    active = asyncio.create_task(d.execute("click", "#submit", ""))
    await asyncio.wait_for(started.wait(), 1)
    await d.ws.inbox.put({"op": "take", "epoch": 1})
    await asyncio.sleep(0)
    assert not d.resume.is_set()
    fail.set()
    with pytest.raises(TimeoutError):
        await active
    await asyncio.wait_for(reader, 1)
    assert d.closed
    assert d.ws.sent.empty()


async def test_resident_transport_loss_suspends_control_without_discarding_display():
    from agent.resident import ResidentDesktop

    d = ResidentDesktop()
    d.may_control = True
    d.ws = Channel()
    first = asyncio.create_task(d.listen())
    assert (await d.ws.request("take", 1))["mode"] == "control"
    await d.ws.inbox.put(None)
    await first
    assert not d.closed and not d.resume.is_set() and not d.may_control
    assert d.mode == "paused"
    queued = asyncio.create_task(d.dispatch("app", action="stop", target="id"))
    await asyncio.sleep(0)
    d.ws = Channel()
    d.may_control = True
    second = asyncio.create_task(d.listen())
    assert (await d.ws.request("view", 2))["mode"] == "paused"
    assert "DESKTOP_HUMAN_CONTROL" in await asyncio.wait_for(queued, 1)
    await d.ws.request("take", 3)
    await d.ws.request("release", 4)
    assert not d.recheck
    await d.ws.inbox.put(None)
    await second


async def test_resident_rejects_changed_scope_and_unavailable_sabio(monkeypatch):
    import httpx

    from agent.resident import ResidentDesktop

    d = ResidentDesktop()
    reply = MagicMock()
    post = AsyncMock(return_value=reply)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    reply.json.return_value = {"scope": "a"}
    await d.authorize({})
    reply.json.return_value = {"scope": "b"}
    with pytest.raises(RuntimeError, match="ownership changed"):
        await d.authorize({})
    post.side_effect = httpx.ConnectError("down")
    with pytest.raises(RuntimeError, match="authorization failed"):
        await d.authorize({"person": "p", "source": "src"})
    assert d.scope == "a"


async def test_paste_requires_current_control_and_stream():
    from agent.desktop import Desktop

    d = Desktop()
    d.ws = Channel()
    d.stop_stream = AsyncMock()
    d.epoch = 3
    d.vnc = MagicMock()
    d.may_control = True
    assert not await d.paste("line\nbreak")
    assert not await d.paste("长" * 257)
    d.paste = AsyncMock(return_value=True)
    for epoch, mode, enabled, stream, expected in [
        (2, "control", True, True, False),
        (3, "watch", True, True, False),
        (3, "control", False, True, False),
        (3, "control", True, False, False),
        (3, "control", True, True, True),
    ]:
        d.mode = mode
        d.may_control = enabled
        d.vnc = MagicMock() if stream else None
        await d.ws.inbox.put({"op": "paste", "epoch": epoch, "text": "中文"})
        await d.ws.inbox.put(None)
        await d.listen()
        if expected:
            d.paste.assert_awaited_once_with("中文")
            assert await d.ws.sent.get() == {"epoch": 3, "pasted": True}
        else:
            d.paste.assert_not_awaited()


async def test_interrupted_browser_drains_inflight_reply_before_reuse():
    from agent.resident import ResidentDesktop

    desk = ResidentDesktop()
    worker = desk.worker = MagicMock(returncode=None)
    worker.stdin.drain = AsyncMock()
    replies = asyncio.Queue()
    worker.stdout.readline = replies.get
    first = asyncio.create_task(desk.execute("inspect", "", ""))
    while not worker.stdin.write.called:
        await asyncio.sleep(0)
    first.cancel()
    second = asyncio.create_task(desk.execute("inspect", "", ""))
    await asyncio.sleep(0)
    assert worker.stdin.write.call_count == 1
    replies.put_nowait(b'{"text":"first"}')
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(first, 1)
    replies.put_nowait(b'{"text":"second"}')
    assert "second" in await asyncio.wait_for(second, 1)
    assert not desk.closed and desk.worker is worker


@pytest.mark.parametrize("mode", ["paused", "control"])
async def test_human_control_allows_reads_and_completion_but_never_queues_writes(mode):
    from agent.resident import ResidentDesktop

    desk = ResidentDesktop()
    desk.resume.clear()
    desk.mode = mode
    desk._command = AsyncMock(return_value="read")
    desk.native = AsyncMock(return_value=[])
    desk.gui = AsyncMock(return_value="read")
    async with asyncio.timeout(1):
        for action in ("tab-list", "inspect", "snapshot", "screenshot"):
            assert await desk.execute(action, "", "") == "read"
        for action in (
            "open",
            "click",
            "press",
            "fill",
            "tab-select",
            "close",
            "unknown",
        ):
            result = await desk.execute(action, "", "")
            assert json.loads(result)["code"] == "DESKTOP_HUMAN_CONTROL"
        for action in ("status", "list"):
            assert await desk.dispatch("app", action=action) == "[]"
        for action in ("start", "stop"):
            result = await desk.dispatch("app", action=action)
            assert json.loads(result)["code"] == "DESKTOP_HUMAN_CONTROL"
        for action in ("screenshot", "windows"):
            assert await desk.dispatch("gui", action=action) == "read"
        for action in (
            "focus",
            "move",
            "click",
            "scroll",
            "drag",
            "key",
            "type",
            "other",
        ):
            result = await desk.dispatch("gui", action=action)
            assert json.loads(result)["code"] == "DESKTOP_HUMAN_CONTROL"
        assert desk.gui.await_count == 2
        assert await desk.dispatch("complete") == "done"
    assert desk._command.await_count == 4 and desk.native.await_count == 2
    assert not desk.resume.is_set()


async def test_temporary_apps_wait_for_explicit_release(monkeypatch):
    from agent import resident

    desk = resident.ResidentDesktop()
    desk.ws = Channel()
    desk.may_control = True
    desk.apps = {"keep": object(), "temporary": object()}
    desk.pending = {"keep": True, "temporary": False}
    terminate = AsyncMock()
    monkeypatch.setattr(resident, "terminate", terminate)
    reader = asyncio.create_task(desk.listen())
    await desk.ws.request("take", 1)
    await desk.finish_apps(True)
    await desk.ws.request("detach", 2)
    terminate.assert_not_awaited()
    assert len(desk.apps) == 2
    await desk.ws.request("release", 3)
    assert list(desk.apps) == ["keep"]
    terminate.assert_awaited_once()
    await desk.ws.inbox.put(None)
    await reader


@pytest.mark.parametrize("take", [False, True])
async def test_cancel_assist_respects_takeover_after_disconnect(take):
    from agent.resident import ResidentDesktop

    desk = ResidentDesktop()
    desk.ws = Channel()
    desk.may_control = True
    reader = asyncio.create_task(desk.listen())
    task = asyncio.create_task(desk.execute("assist", "", ""))
    assert await asyncio.wait_for(desk.ws.sent.get(), 1) == {"assist": True}
    if take:
        assert (await desk.ws.request("take", 1))["mode"] == "control"
        await desk.ws.inbox.put(None)
        await reader
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    if not take:
        await desk.ws.inbox.put(None)
        await reader
        assert desk.resume.is_set() and desk.mode == "watch"
        assert desk.ws.sent.get_nowait() == {"assist": False}
    else:
        assert not desk.resume.is_set() and desk.mode == "paused"
        assert desk.ws.sent.empty()


async def test_assist_send_failure_restores_watch():
    from agent.desktop import Desktop

    desk = Desktop()
    desk.may_control = True
    desk.ws = Channel()
    desk.ws.send = AsyncMock(side_effect=OSError("offline"))
    with pytest.raises(OSError, match="offline"):
        await desk.execute("assist", "", "")
    assert desk.resume.is_set() and desk.mode == "watch"


async def test_assist_timeout_restores_watch():
    from agent.desktop import Desktop

    desk = Desktop()
    desk.may_control = True
    desk.ws = Channel()
    desk.resume.wait = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        await desk.execute("assist", "", "")
    assert desk.resume.is_set() and desk.mode == "watch"
    assert desk.ws.sent.get_nowait() == {"assist": True}
    assert desk.ws.sent.get_nowait() == {"assist": False}


async def test_assist_cancel_during_takeover_keeps_automation_blocked():
    from agent.resident import ResidentDesktop

    desk = ResidentDesktop()
    desk.ws = Channel()
    desk.may_control = True
    draining = asyncio.Event()
    drained = asyncio.Event()

    async def stop_stream():
        draining.set()
        await drained.wait()

    desk.stop_stream = stop_stream
    reader = asyncio.create_task(desk.listen())
    task = asyncio.create_task(desk.execute("assist", "", ""))
    assert await asyncio.wait_for(desk.ws.sent.get(), 1) == {"assist": True}
    await desk.ws.inbox.put({"op": "take", "epoch": 1})
    await asyncio.wait_for(draining.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not desk.resume.is_set()
    drained.set()
    assert await asyncio.wait_for(desk.ws.sent.get(), 1) == {
        "mode": "control",
        "epoch": 1,
    }
    assert (await desk.ws.request("release", 2))["mode"] == "watch"
    assert desk.resume.is_set()
    await desk.ws.inbox.put(None)
    await reader


async def test_takeover_drains_cancelled_gui_gesture():
    from agent.resident import ResidentDesktop

    desk = ResidentDesktop()
    desk.may_control = True
    desk.ws = Channel()
    started, finish = asyncio.Event(), asyncio.Event()

    async def gesture(request):
        started.set()
        await finish.wait()

    desk.gui = gesture
    reader = asyncio.create_task(desk.listen())
    drag = asyncio.create_task(desk.dispatch("gui", action="drag"))
    await asyncio.wait_for(started.wait(), 1)
    drag.cancel()
    await desk.ws.inbox.put({"op": "take", "epoch": 1})
    await asyncio.sleep(0)
    assert not desk.resume.is_set() and desk.ws.sent.empty()
    assert not drag.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await drag
    assert await asyncio.wait_for(desk.ws.sent.get(), 1) == {
        "mode": "control",
        "epoch": 1,
    }
    await desk.ws.inbox.put(None)
    await reader


async def test_gui_screenshot_sent_to_model_as_user_image():
    import base64

    import httpx
    from agno.agent import Agent
    from agno.media import Image
    from agno.models.openai import OpenAIChat
    from agno.tools import ToolResult
    from openai import AsyncOpenAI

    from agent import desktop

    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        message = {"role": "assistant", "content": "ok"}
        if len(requests) == 1:
            message["tool_calls"] = [
                {
                    "id": "screen",
                    "type": "function",
                    "function": {
                        "name": "desktop_gui",
                        "arguments": '{"action":"screenshot"}',
                    },
                }
            ]
        return httpx.Response(
            200,
            json={
                "id": "fixture",
                "model": "gpt-4o",
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if len(requests) == 1 else "stop",
                    }
                ],
            },
        )

    desk = MagicMock()
    desk.run = "direct"
    desk.request = AsyncMock(
        return_value=ToolResult(
            content="Desktop PNG",
            images=[Image(content=base64.b64decode(png), mime_type="image/png")],
        )
    )
    token = desktop.current.set(desk)
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            model = OpenAIChat(
                id="gpt-4o", async_client=AsyncOpenAI(api_key="mock", http_client=http)
            )
            agent = Agent(model=model, tools=[desktop.desktop_gui], telemetry=False)
            await agent.arun("Inspect the desktop")
    finally:
        desktop.current.reset(token)
    desk.request.assert_awaited_once()
    assert len(requests) == 2
    last = requests[1]["messages"][-1]
    assert last["role"] == "user"
    assert any(
        item.get("image_url", {}).get("url") == "data:image/png;base64," + png
        for item in last["content"]
    )
