"""
test_process.py — process_message 流式推理测试

覆盖 agno_agent.py 中：
  - process_message (direct / group / typing / exception / cancel)
  - _buffer_stream / _flush_stream 合并逻辑
  - _send_stream_event meta 格式
  - typing_heartbeat 心跳行为
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
import pytest
from unittest.mock import AsyncMock, MagicMock, patch, call

from sabio_client_sdk.protocol import (
    ChatMessage,
    SendMessageOptions,
    SendTypingOptions,
)
from sabio_client_sdk import find_sabio_meta


# ── helpers ────────────────────────────────────────────────────────────────────

def _get_mod():
    import importlib
    if "agno_agent" in sys.modules:
        return sys.modules["agno_agent"]
    return importlib.import_module("agno_agent")


def _get_process_mod():
    import importlib
    if "agent.process" in sys.modules:
        return sys.modules["agent.process"]
    return importlib.import_module("agent.process")


def _get_learning_mod():
    import importlib
    if "agent.learning" in sys.modules:
        return sys.modules["agent.learning"]
    return importlib.import_module("agent.learning")


def _make_mock_client():
    client = MagicMock()
    client.send_typing  = MagicMock()
    client.send_message = AsyncMock()
    client.send_stream_event = AsyncMock()
    return client


def _make_mock_agent(chunks=None):
    """构造一个 mock agent，arun() 产出指定 chunks。"""
    from agent.process import StreamEventType  # 已在 sys.modules 中

    agent = MagicMock()
    agent.post_hooks = []
    agent.additional_context = ""

    if chunks is None:
        # 默认：RunStarted → content delta → RunCompleted
        from unittest.mock import MagicMock as MM

        started = MM()
        started.__class__ = _get_started_cls()
        started.run_id = "run-001"
        started.model = "gpt-4o"
        started.model_provider = "openai"

        content = MM()
        content.__class__ = _get_content_cls()
        content.content = "Hello"
        content.reasoning_content = None

        completed = MM()
        completed.__class__ = _get_completed_cls()

        chunks = [started, content, completed]

    async def _fake_arun(*args, **kwargs):
        for chunk in chunks:
            yield chunk

    agent.arun = _fake_arun
    agent.id   = "agent-test"
    agent.name = "TestAgent"
    agent.db   = None
    agent.team_id = None
    agent.workflow_id = None
    return agent


def _get_started_cls():
    from agno.run.agent import RunStartedEvent
    return RunStartedEvent


def _get_content_cls():
    from agno.run.agent import RunContentEvent
    return RunContentEvent


def _get_completed_cls():
    from agno.run.agent import RunCompletedEvent
    return RunCompletedEvent


# ── _send_stream_event meta 格式 ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_send_stream_event_format():
    """stream meta 格式正确：使用 sabio://stream/v1。"""
    mod = _get_process_mod()
    client = _make_mock_client()

    await mod._send_stream_event(
        client=client,
        kind="direct",
        to="user-1",
        run_id="run-001",
        event_type=mod.StreamEventType.RUN_STARTED,
        data={"model": "gpt-4o"},
    )

    assert client.send_message.called
    opts: SendMessageOptions = client.send_message.call_args[0][0]
    content = opts.content

    assert content == "![](sabio://stream/v1?event=run_started&runId=run-001&model=gpt-4o)"


@pytest.mark.asyncio
async def test_send_content_delta_stream_event_keeps_delta_in_body():
    """content_delta 的文本在正文里，且不写入 meta query。"""
    mod = _get_process_mod()
    client = _make_mock_client()

    await mod._send_stream_event(
        client=client,
        kind="direct",
        to="user-1",
        run_id="run-001",
        event_type=mod.StreamEventType.CONTENT_DELTA,
        data={"delta": "Hello "},
    )

    opts: SendMessageOptions = client.send_message.call_args[0][0]
    assert opts.content == "Hello \n\n![](sabio://stream/v1?event=content_delta&runId=run-001)"
    assert "delta=" not in opts.content


# ── typing_heartbeat 测试 ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_typing_heartbeat_stops_on_event(direct_msg):
    """stop_event 被设置后，心跳协程在当前等待完成后退出，不再重发 start。"""
    mod = _get_process_mod()
    client = _make_mock_client()
    stop_event = asyncio.Event()

    task = asyncio.create_task(
        mod.typing_heartbeat(client, direct_msg, "user-1", stop_event)
    )
    # 短暂等待确保 heartbeat 进入 wait_for
    await asyncio.sleep(0.05)
    stop_event.set()
    await asyncio.wait_for(task, timeout=1.0)

    # stop_event 立即触发，send_typing 不应被调用（未超 8s）
    assert client.send_typing.call_count == 0


@pytest.mark.asyncio
async def test_typing_heartbeat_resends(direct_msg, monkeypatch):
    """超时未停止时重发 typing start。用极短 timeout 快速验证。"""
    mod = _get_process_mod()
    client = _make_mock_client()
    stop_event = asyncio.Event()

    # 把心跳 interval 缩短为 0.05s（patch 掉 wait_for timeout）
    original_wait_for = asyncio.wait_for

    async def _fast_wait_for(coro, timeout):
        return await original_wait_for(coro, timeout=0.05)

    monkeypatch.setattr(asyncio, "wait_for", _fast_wait_for)

    task = asyncio.create_task(
        mod.typing_heartbeat(client, direct_msg, "user-1", stop_event)
    )

    # 等约 3 个周期
    await asyncio.sleep(0.2)
    stop_event.set()
    await asyncio.wait_for(task, timeout=1.0)

    # 应该被调用了多次（至少 2 次）
    assert client.send_typing.call_count >= 2


# ── process_message 测试 ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_process_message_direct(direct_msg):
    """私聊消息：reply_to=from_user，收到 RUN_STARTED + RUN_COMPLETED marker。"""
    process_mod = _get_process_mod()
    learning_mod = _get_learning_mod()
    client = _make_mock_client()
    mock_agent = _make_mock_agent()

    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "LEARNING_ENABLED", False), \
         patch.object(learning_mod, "_learning_machine", None):

        await process_mod.process_message(client, direct_msg)

    # 所有发出的消息
    sent = [c.args[0] for c in client.send_message.call_args_list]
    contents = [s.content for s in sent]

    # 应该有 RUN_STARTED 和 RUN_COMPLETED marker
    assert any("run_started" in c for c in contents)
    assert any("run_completed" in c for c in contents)

    # reply_to 应该是 from_user
    for s in sent:
        assert s.to == direct_msg.from_user


@pytest.mark.asyncio
async def test_process_message_caches_completed_usage(direct_msg):
    """RunCompletedEvent 应自动更新当前 Sabio 会话的 usage 缓存。"""
    from agno.metrics import RunMetrics
    from agno.run.agent import RunCompletedEvent, RunStartedEvent
    from agent.usage import clear_cached_session_usage, get_cached_session_usage

    process_mod = _get_process_mod()
    client = _make_mock_client()
    mock_agent = _make_mock_agent(chunks=[
        RunStartedEvent(run_id="run-usage", model="gpt-4o", model_provider="openai"),
        RunCompletedEvent(
            run_id="run-usage",
            metrics=RunMetrics(input_tokens=3000, output_tokens=500, total_tokens=3500),
        ),
    ])
    clear_cached_session_usage()

    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "learning_is_enabled", return_value=False):
        await process_mod.process_message(client, direct_msg)

    usage = get_cached_session_usage("direct:user-1")
    assert usage is not None
    assert usage["inputTokens"] == 3000
    assert usage["contextWindowUsedTokens"] == 3500

    completed_messages = [
        call.args[0].content
        for call in client.send_message.await_args_list
        if "event=run_completed" in call.args[0].content
    ]
    assert len(completed_messages) == 1
    completed_meta = find_sabio_meta(completed_messages[0], "stream", 1)
    assert completed_meta is not None
    assert json.loads(completed_meta.fields["usage"])["totalTokens"] == 3500


@pytest.mark.asyncio
async def test_process_message_group(group_msg):
    """群聊消息：reply_to=msg.to（群组 id）。"""
    process_mod = _get_process_mod()
    learning_mod = _get_learning_mod()
    client = _make_mock_client()
    mock_agent = _make_mock_agent()

    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "LEARNING_ENABLED", False), \
         patch.object(learning_mod, "_learning_machine", None):

        await process_mod.process_message(client, group_msg)

    sent = [c.args[0] for c in client.send_message.call_args_list]
    for s in sent:
        assert s.to == group_msg.to


@pytest.mark.asyncio
async def test_process_message_appends_sender_tag_after_multimodal_cleanup():
    """应先移除 Sabio meta、解析图片，再把 senderTag 追加到最终模型输入。"""
    from agno.models.message import Message

    process_mod = _get_process_mod()
    learning_mod = _get_learning_mod()
    client = _make_mock_client()
    mock_agent = _make_mock_agent(chunks=[])
    captured: dict[str, Message] = {}

    async def capture_arun(input_value, **kwargs):
        captured["input"] = input_value
        if False:
            yield None

    mock_agent.arun = capture_arun
    msg = ChatMessage(
        id="msg-with-meta",
        kind="direct",
        from_user="user-1",
        from_name="Alice",
        from_kind="person",
        to="agent-test",
        content=(
            "看图 ![pic](https://example.com/a.png)\n\n"
            "![](sabio://wfe/v1?type=task&event=dispatch)"
        ),
        ts=1700000003,
    )

    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "learning_is_enabled", return_value=False), \
         patch.object(learning_mod, "_learning_machine", None):
        await process_mod.process_message(client, msg)

    model_input = captured["input"]
    assert isinstance(model_input, Message)
    assert "sabio://" not in (model_input.content or "")
    assert str(model_input.content).endswith(
        "[from: Alice (user-1)] [ts: 1700000003] [id: msg-with-meta]"
    )
    assert model_input.images is not None
    assert model_input.images[0].url == "https://example.com/a.png"


@pytest.mark.asyncio
async def test_process_message_typing_sent(direct_msg):
    """推理开始前发送 typing start，finally 发送 typing stop。"""
    process_mod = _get_process_mod()
    learning_mod = _get_learning_mod()
    client = _make_mock_client()
    mock_agent = _make_mock_agent()

    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "LEARNING_ENABLED", False), \
         patch.object(learning_mod, "_learning_machine", None):

        await process_mod.process_message(client, direct_msg)

    typing_calls = client.send_typing.call_args_list
    statuses = [c.args[0].status for c in typing_calls]

    assert "start" in statuses
    assert "stop"  in statuses


@pytest.mark.asyncio
async def test_process_message_exception(direct_msg):
    """agent.arun() 抛异常时：发送错误提示消息，typing stop 仍被发送（finally 保护）。"""
    process_mod = _get_process_mod()
    client = _make_mock_client()
    mock_agent = MagicMock()
    mock_agent.post_hooks = []
    mock_agent.additional_context = ""

    async def _failing_arun(*args, **kwargs):
        raise RuntimeError("LLM 挂了")
        # unreachable, but makes it an async generator
        yield  # noqa

    mock_agent.arun = _failing_arun

    learning_mod = _get_learning_mod()
    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "LEARNING_ENABLED", False), \
         patch.object(learning_mod, "_learning_machine", None):

        await process_mod.process_message(client, direct_msg)

    # 应该发出错误消息
    sent_contents = [c.args[0].content for c in client.send_message.call_args_list]
    assert any("出错" in c or "LLM 挂了" in c for c in sent_contents)

    # typing stop 仍被发送
    statuses = [c.args[0].status for c in client.send_typing.call_args_list]
    assert "stop" in statuses


@pytest.mark.asyncio
async def test_process_message_run_cancelled(direct_msg):
    """推理被 cancel：CancelledError 向上传播，typing stop 仍被发送（finally 保护）。"""
    process_mod = _get_process_mod()
    client = _make_mock_client()
    mock_agent = MagicMock()
    mock_agent.post_hooks = []
    mock_agent.additional_context = ""

    async def _cancelled_arun(*args, **kwargs):
        raise asyncio.CancelledError()
        yield  # noqa

    mock_agent.arun = _cancelled_arun

    learning_mod = _get_learning_mod()
    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "LEARNING_ENABLED", False), \
         patch.object(learning_mod, "_learning_machine", None):

        with pytest.raises(asyncio.CancelledError):
            await process_mod.process_message(client, direct_msg)

    # typing stop 仍被发送
    statuses = [c.args[0].status for c in client.send_typing.call_args_list]
    assert "stop" in statuses


# ── _buffer_stream / _flush_stream 逻辑（通过 process_message 集成验证）────────

def test_split_complete_markdown_resource_prefix_handles_image_and_file():
    """流式边界解析同时保护未闭合的图片与文件 Markdown。"""
    process_mod = _get_process_mod()

    assert process_mod._split_complete_markdown_resource_prefix("图片：![预览](/tmp/res") == (
        "图片：",
        "![预览](/tmp/res",
    )
    assert process_mod._split_complete_markdown_resource_prefix("文件：[报告](/tmp/report") == (
        "文件：",
        "[报告](/tmp/report",
    )


@pytest.mark.asyncio
async def test_buffer_stream_merges_content_delta(direct_msg):
    """连续两个 CONTENT_DELTA 被合并为一个 stream meta 消息，只发一次。"""
    client = _make_mock_client()

    # 构造两个连续 content delta，然后 RunCompleted
    from agno.run.agent import RunStartedEvent, RunContentEvent, RunCompletedEvent
    from unittest.mock import MagicMock as MM

    started = MM(spec=RunStartedEvent)
    started.run_id = "run-merge"
    started.model = "gpt-4o"
    started.model_provider = "openai"

    delta1 = MM(spec=RunContentEvent)
    delta1.content = "Hello "
    delta1.reasoning_content = None

    delta2 = MM(spec=RunContentEvent)
    delta2.content = "World"
    delta2.reasoning_content = None

    completed = MM(spec=RunCompletedEvent)

    mock_agent = _make_mock_agent(chunks=[started, delta1, delta2, completed])

    process_mod = _get_process_mod()
    learning_mod = _get_learning_mod()
    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "LEARNING_ENABLED", False), \
         patch.object(learning_mod, "_learning_machine", None):

        await process_mod.process_message(client, direct_msg)

    # 找出所有 content_delta stream meta
    contents = [c.args[0].content for c in client.send_message.call_args_list]
    delta_markers = [c for c in contents if "content_delta" in c]

    # 两个 delta 应合并为一个消息，文本在正文里，不在 meta query 里。
    assert len(delta_markers) == 1
    assert delta_markers[0].startswith("Hello World\n\n")
    assert "![](sabio://stream/v1?event=content_delta&runId=run-merge)" in delta_markers[0]
    assert "delta=" not in delta_markers[0]


@pytest.mark.asyncio
async def test_buffer_stream_flush_on_type_change(direct_msg):
    """类型切换时（content_delta → tool_call_started）先 flush 上一条。"""
    client = _make_mock_client()

    from agno.run.agent import (
        RunStartedEvent, RunContentEvent,
        ToolCallStartedEvent, RunCompletedEvent,
    )
    from unittest.mock import MagicMock as MM

    started = MM(spec=RunStartedEvent)
    started.run_id = "run-flush"
    started.model = "gpt-4o"
    started.model_provider = "openai"

    delta = MM(spec=RunContentEvent)
    delta.content = "Thinking..."
    delta.reasoning_content = None

    tool_start = MM(spec=ToolCallStartedEvent)
    tool_mock = MM()
    tool_mock.tool_name = "web_search"
    tool_mock.tool_args = {"query": "test"}
    tool_start.tool = tool_mock

    completed = MM(spec=RunCompletedEvent)

    mock_agent = _make_mock_agent(chunks=[started, delta, tool_start, completed])

    process_mod = _get_process_mod()
    learning_mod = _get_learning_mod()
    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "LEARNING_ENABLED", False), \
         patch.object(learning_mod, "_learning_machine", None):

        await process_mod.process_message(client, direct_msg)

    contents = [c.args[0].content for c in client.send_message.call_args_list]
    delta_markers   = [c for c in contents if "content_delta"    in c]
    toolcall_markers = [c for c in contents if "tool_call_started" in c]

    # 类型切换后，content_delta 和 tool_call_started 应各有一个
    assert len(delta_markers)    >= 1
    assert len(toolcall_markers) >= 1


@pytest.mark.asyncio
async def test_buffer_stream_keeps_split_attachment_across_tool_event(direct_msg):
    """工具事件触发 flush 时，附件 Markdown 应等待后续 delta 补全后再上传。"""
    client = _make_mock_client()

    from agno.run.agent import (
        RunStartedEvent, RunContentEvent,
        ToolCallStartedEvent, RunCompletedEvent,
    )
    from unittest.mock import MagicMock as MM

    started = MM(spec=RunStartedEvent)
    started.run_id = "run-attachment"
    started.model = "gpt-4o"
    started.model_provider = "openai"

    delta1 = MM(spec=RunContentEvent)
    delta1.content = "结果：![图](/tmp/res"
    delta1.reasoning_content = None

    tool_start = MM(spec=ToolCallStartedEvent)
    tool_start.tool = MM(tool_name="web_search", tool_args={"query": "test"})

    delta2 = MM(spec=RunContentEvent)
    delta2.content = "ult.png) 完成"
    delta2.reasoning_content = None

    completed = MM(spec=RunCompletedEvent)
    mock_agent = _make_mock_agent(chunks=[started, delta1, tool_start, delta2, completed])

    process_mod = _get_process_mod()
    upload_mock = AsyncMock(return_value=["attachment-1"])
    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "learning_is_enabled", return_value=False), \
         patch.object(process_mod, "_upload_reply_attachments", upload_mock), \
         patch.object(process_mod, "enqueue_learning", AsyncMock()):
        await process_mod.process_message(client, direct_msg)

    delta_contents = [
        call.args[0].content.split("\n\n![](sabio://stream/", 1)[0]
        for call in client.send_message.call_args_list
        if "event=content_delta" in call.args[0].content
    ]
    assert "".join(delta_contents) == "结果：![图](/tmp/result.png) 完成"
    uploaded_contents = [call.args[1] for call in upload_mock.await_args_list]
    assert any("![图](/tmp/result.png)" in content for content in uploaded_contents)
    assert all("![图](/tmp/res\n\n" not in content for content in uploaded_contents)


@pytest.mark.asyncio
async def test_buffer_stream_flushes_incomplete_resource_verbatim_at_terminal(direct_msg):
    """流结束时未闭合的 Markdown 也必须按模型原文排空。"""
    client = _make_mock_client()

    from agno.run.agent import RunStartedEvent, RunContentEvent, RunCompletedEvent
    from unittest.mock import MagicMock as MM

    started = MM(spec=RunStartedEvent)
    started.run_id = "run-incomplete"
    started.model = "gpt-4o"
    started.model_provider = "openai"

    delta = MM(spec=RunContentEvent)
    delta.content = "结果：![图](/tmp/incomplete"
    delta.reasoning_content = None

    completed = MM(spec=RunCompletedEvent)
    mock_agent = _make_mock_agent(chunks=[started, delta, completed])

    process_mod = _get_process_mod()
    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "learning_is_enabled", return_value=False), \
         patch.object(process_mod, "enqueue_learning", AsyncMock()):
        await process_mod.process_message(client, direct_msg)

    delta_contents = [
        call.args[0].content.split("\n\n![](sabio://stream/", 1)[0]
        for call in client.send_message.call_args_list
        if "event=content_delta" in call.args[0].content
    ]
    assert "".join(delta_contents) == "结果：![图](/tmp/incomplete"


@pytest.mark.asyncio
async def test_buffer_stream_flushes_pending_resource_when_cancelled(direct_msg):
    """运行中断时，已跨事件暂存的资源尾缀也应由独立任务原样补发。"""
    client = _make_mock_client()

    from agno.run.agent import RunStartedEvent, RunContentEvent, ToolCallStartedEvent
    from unittest.mock import MagicMock as MM

    started = MM(spec=RunStartedEvent)
    started.run_id = "run-cancelled-attachment"
    started.model = "gpt-4o"
    started.model_provider = "openai"

    delta = MM(spec=RunContentEvent)
    delta.content = "结果：![图](/tmp/incomplete"
    delta.reasoning_content = None

    tool_start = MM(spec=ToolCallStartedEvent)
    tool_start.tool = MM(tool_name="web_search", tool_args={"query": "test"})

    mock_agent = _make_mock_agent()

    async def cancelled_arun(*args, **kwargs):
        yield started
        yield delta
        yield tool_start
        raise asyncio.CancelledError()

    mock_agent.arun = cancelled_arun
    process_mod = _get_process_mod()
    with patch.object(process_mod, "get_agent", return_value=mock_agent), \
         patch.object(process_mod, "learning_is_enabled", return_value=False), \
         patch.object(process_mod, "enqueue_learning", AsyncMock()):
        with pytest.raises(asyncio.CancelledError):
            await process_mod.process_message(client, direct_msg)
        await asyncio.sleep(0.01)

    delta_contents = [
        call.args[0].content.split("\n\n![](sabio://stream/", 1)[0]
        for call in client.send_message.call_args_list
        if "event=content_delta" in call.args[0].content
    ]
    assert "".join(delta_contents) == "结果：![图](/tmp/incomplete"
    assert any("event=run_completed" in call.args[0].content for call in client.send_message.call_args_list)
# ── build_multimodal_input：code span 内的链接不应被当作附件 ────────────────────

@pytest.mark.asyncio
async def test_build_multimodal_input_code_span_link_ignored():
    """反引号 code span 内的 Markdown 链接不应触发附件解析，原样返回字符串。"""
    from agent.process import build_multimodal_input

    # 行内 code span 包裹的链接
    text = "  `[详细报告](./report.md)`  "
    result = await build_multimodal_input(text)
    assert isinstance(result, str)
    assert result == text  # 无附件，原样返回


@pytest.mark.asyncio
async def test_build_multimodal_input_fenced_code_block_link_ignored():
    """fenced code block 内的 Markdown 链接不应触发附件解析。"""
    from agent.process import build_multimodal_input

    text = "看这里：\n```\n[详细报告](./report.md)\n```\n完毕"
    result = await build_multimodal_input(text)
    assert isinstance(result, str)
    assert result == text


@pytest.mark.asyncio
async def test_build_multimodal_input_real_link_outside_code_span_as_text():
    """code span 外的真实非图片链接当作普通文本处理，不抛异常。"""
    from agent.process import build_multimodal_input
    from agno.models.message import Message

    text = "参考 [文档](./report.md) 这里"
    result = await build_multimodal_input(text)
    # 包含附件 token，返回 Message，非图片 URL 被降级为 text block
    assert isinstance(result, Message)
    content = result.content
    assert any(b.get("type") == "text" and "./report.md" in b.get("text", "") for b in content)


@pytest.mark.asyncio
async def test_build_multimodal_input_plain_text_unchanged():
    """纯文本（无任何 Markdown 链接）原样返回。"""
    from agent.process import build_multimodal_input

    text = "这是纯文本，没有任何链接"
    result = await build_multimodal_input(text)
    assert result == text


@pytest.mark.asyncio
async def test_build_multimodal_input_sabio_meta_image_ignored():
    """Sabio meta 使用图片语法，但不应被当成附件加载。"""
    from agent.process import build_multimodal_input

    text = "hello\n\n![](sabio://stream/v1?event=content_delta&runId=r1)"
    result = await build_multimodal_input(text)
    assert isinstance(result, str)
    assert result == "hello"


@pytest.mark.asyncio
async def test_build_multimodal_input_sabio_meta_with_real_image():
    """真实图片正常进入多模态，Sabio meta 从正文里剥离。"""
    from agent.process import build_multimodal_input
    from agno.models.message import Message

    text = "看图\n\n![pic](https://example.com/a.png)\n\n![](sabio://wfe/v1?type=task&event=dispatch)"
    result = await build_multimodal_input(text)
    assert isinstance(result, Message)
    assert result.images is not None
    assert len(result.images) == 1
    assert result.images[0].url == "https://example.com/a.png"
    assert "sabio://" not in (result.content or "")


@pytest.mark.asyncio
async def test_build_multimodal_input_rejects_local_image_path():
    """聊天图片不能读取 Agent 容器中的本地文件。"""
    from agent.process import FileLoadError, build_multimodal_input

    with pytest.raises(FileLoadError, match="禁止从聊天消息读取本地图片路径"):
        await build_multimodal_input("请分析 ![secret](/etc/passwd)")


@pytest.mark.asyncio
async def test_build_multimodal_input_mixed_code_span_and_real_link():
    """code span 内伪链接 + code span 外真实非图片链接，不抛异常，非图片降级为文本。"""
    from agent.process import build_multimodal_input
    from agno.models.message import Message

    # code span 里的链接 + 外面的真实非图片链接
    text = "用 `[dummy](./fake.md)` 查看，也见 [真实文档](./real.pdf)"
    result = await build_multimodal_input(text)
    assert isinstance(result, Message)
    content = result.content
    # code span 外的非图片链接被降级为 text block
    assert any(b.get("type") == "text" and "./real.pdf" in b.get("text", "") for b in content)


@pytest.mark.asyncio
async def test_build_multimodal_input_reads_sabio_attachment_from_shared_path(monkeypatch):
    """Sabio SDK 下载的图片应转换为可 JSON 序列化的 Data URL。"""
    from agno.models.message import Message
    from sabio_client_sdk import DownloadedImage

    process_mod = _get_process_mod()
    download = AsyncMock(
        return_value=DownloadedImage(
            source_url="https://sabio.example.com/uploads/attachments/session/image.png",
            content=b"\x89PNG\r\n\x1a\n",
            mime_type="image/png",
        )
    )
    monkeypatch.setattr(process_mod, "download_sabio_image", download)

    result = await process_mod.build_multimodal_input(
        "看图 ![pic](https://sabio.example.com/uploads/attachments/session/image.png)"
    )

    assert isinstance(result, Message)
    assert result.images is not None
    assert result.images[0].url == "data:image/png;base64,iVBORw0KGgo="
    assert result.images[0].content is None
    assert result.model_dump_json(exclude_none=True)
    download.assert_awaited_once_with(
        "https://sabio.example.com/uploads/attachments/session/image.png",
        "http://localhost:3000",
        "test-token",
    )


@pytest.mark.asyncio
async def test_build_multimodal_input_rejects_oversized_sabio_attachment(monkeypatch):
    """SDK 下载错误应转换为现有 FileLoadError。"""
    from sabio_client_sdk import AttachmentLoadError

    process_mod = _get_process_mod()
    download = AsyncMock(
        side_effect=AttachmentLoadError(
            "https://sabio.example.com/uploads/attachments/session/image.png",
            "附件大小超过 5242880 字节限制",
        )
    )
    monkeypatch.setattr(process_mod, "download_sabio_image", download)

    with pytest.raises(process_mod.FileLoadError, match="超过 5242880 字节"):
        await process_mod.build_multimodal_input(
            "![pic](https://sabio.example.com/uploads/attachments/session/image.png)"
        )


@pytest.mark.asyncio
async def test_build_multimodal_input_adds_pdf_as_agno_file(monkeypatch):
    """显式 Sabio 普通附件应下载并放入 Message.files。"""
    from agno.models.message import Message
    from sabio_client_sdk import DownloadedAttachment

    process_mod = _get_process_mod()
    download = AsyncMock(return_value=DownloadedAttachment(
        source_url="https://channel.example.com/uploads/attachments/s/report.pdf",
        file_name="报告.pdf",
        content=b"pdf-data",
        mime_type="application/pdf",
        size=8,
    ))
    monkeypatch.setattr(process_mod, "download_sabio_attachment", download)

    result = await process_mod.build_multimodal_input(
        "请分析\n\n[📎 报告.pdf](https://channel.example.com/uploads/attachments/s/report.pdf)"
    )

    assert isinstance(result, Message)
    assert result.content == "请分析"
    assert result.files and result.files[0].filename == "报告.pdf"
    assert result.files[0].content is None
    assert Path(result.files[0].filepath).read_bytes() == b"pdf-data"
    assert result.model_dump_json(exclude_none=True)
    Path(result.files[0].filepath).unlink()


@pytest.mark.asyncio
async def test_build_multimodal_input_adds_feishu_voice_as_agno_audio(monkeypatch):
    """飞书语音标记应恢复 OPUS 文件名并放入 Message.audio。"""
    from agno.models.message import Message
    from sabio_client_sdk import DownloadedAttachment

    process_mod = _get_process_mod()
    voice_url = (
        "https://channel.example.com/uploads/attachments/session/"
        "0044800c-b1ad-4de9-8360-3a29db135ccb.opus"
    )
    download = AsyncMock(return_value=DownloadedAttachment(
        source_url=voice_url,
        file_name="0044800c-b1ad-4de9-8360-3a29db135ccb.opus",
        content=b"opus-data",
        mime_type="audio/opus",
        size=9,
    ))
    monkeypatch.setattr(process_mod, "download_sabio_attachment", download)

    result = await process_mod.build_multimodal_input(
        f"[🎤 语音 2秒]({voice_url})\n\n[from: 杨旭 (feishu-user)]"
    )

    assert isinstance(result, Message)
    assert result.content == "[from: 杨旭 (feishu-user)]"
    assert result.audio and result.audio[0].mime_type == "audio/opus"
    assert Path(result.audio[0].filepath).read_bytes() == b"opus-data"
    download.assert_awaited_once_with(
        voice_url,
        "0044800c-b1ad-4de9-8360-3a29db135ccb.opus",
        process_mod.SERVER_URL,
        process_mod.API_TOKEN,
    )
    Path(result.audio[0].filepath).unlink()


@pytest.mark.asyncio
async def test_build_multimodal_input_keeps_unsupported_attachment(monkeypatch):
    """不支持的文件类型应保留 Markdown URL，并给出明确提示。"""
    from agno.models.message import Message
    from sabio_client_sdk import DownloadedAttachment

    process_mod = _get_process_mod()
    monkeypatch.setattr(process_mod, "download_sabio_attachment", AsyncMock(return_value=DownloadedAttachment(
        source_url="https://channel.example.com/uploads/attachments/s/archive.zip",
        file_name="archive.zip",
        content=b"zip",
        mime_type="application/zip",
        size=3,
    )))
    result = await process_mod.build_multimodal_input(
        "[📎 archive.zip](https://channel.example.com/uploads/attachments/s/archive.zip)"
    )

    assert isinstance(result, Message)
    assert "archive.zip" in result.content
    assert "可能无法直接读取" in result.content


def test_restart_command_requires_sabio_meta():
    """重启命令只接受结构化 agent meta，旧裸 [restart] 不再触发控制行为。"""
    mod = _get_mod()

    assert mod._is_restart_command('重启命令\n\n![](sabio://agent/v1?command=restart)') is True
    assert mod._is_restart_command('请重启一下\n\n![](sabio://agent/v1?command=restart)') is True
    assert mod._is_restart_command('[restart]') is False
    assert mod._is_restart_command('普通消息') is False


@pytest.mark.asyncio
async def test_clear_session_history_deletes_session_row():
    """清理会话历史只删除当前 session 的 agno_sessions 记录。"""
    mod = _get_mod()

    mock_result = MagicMock()
    mock_result.rowcount = 1

    mock_conn = MagicMock()
    mock_conn.execute.return_value = mock_result

    mock_begin = MagicMock()
    mock_begin.__enter__ = MagicMock(return_value=mock_conn)
    mock_begin.__exit__ = MagicMock(return_value=False)

    mock_engine = MagicMock()
    mock_engine.begin.return_value = mock_begin

    async def _run_sync(func, *args, **kwargs):
        return func(*args, **kwargs)

    with patch("sqlalchemy.create_engine", return_value=mock_engine), \
         patch("asyncio.to_thread", side_effect=_run_sync):
        deleted = await mod._clear_session_history("direct:user-1")

    assert deleted == 1
    sql_arg, params = mock_conn.execute.call_args.args
    assert "DELETE FROM agno_sessions WHERE session_id = :session_id" in str(sql_arg)
    assert params == {"session_id": "direct:user-1"}
    mock_engine.dispose.assert_called_once()
