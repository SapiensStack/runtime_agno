"""
test_session.py — Session 串行化 / 消息队列测试

覆盖：
  - agent/session.py：enqueue_message / session_worker / _restart_worker_if_needed
  - agent/process.py（via agno_agent re-export）：record_group_message / _is_text_message
"""
from __future__ import annotations

import asyncio
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from sabio_client_sdk.protocol import ChatMessage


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


def _get_session_mod():
    import importlib
    if "agent.session" in sys.modules:
        return sys.modules["agent.session"]
    return importlib.import_module("agent.session")


def _make_mock_client():
    client = MagicMock()
    client.send_typing  = MagicMock()
    client.send_message = AsyncMock()
    return client


def _make_direct_msg(user_id="user-1", content="hello") -> ChatMessage:
    return ChatMessage(
        id=f"msg-{user_id}",
        kind="direct",
        from_user=user_id,
        from_name="User",
        from_kind="person",
        to="agent-test",
        content=content,
        ts=1700000000,
    )


def _make_group_msg(content="大家好") -> ChatMessage:
    return ChatMessage(
        id="msg-g",
        kind="group",
        from_user="user-1",
        from_name="Alice",
        from_kind="person",
        to="group-1",
        content=content,
        ts=1700000001,
        group_name="Tech",
    )


# ── _is_text_message 测试 ─────────────────────────────────────────────────────

class TestIsTextMessage:
    def test_plain_text(self):
        """普通文本返回 True。"""
        mod = _get_process_mod()
        assert mod._is_text_message("Hello World") is True

    def test_content_delta_marker(self):
        """content_delta 类型 stream meta 返回 True。"""
        mod = _get_process_mod()
        content = "hi\n\n![](sabio://stream/v1?event=content_delta&runId=r1)"
        assert mod._is_text_message(content) is True

    def test_tool_call_started_marker(self):
        """tool_call_started stream meta 返回 False。"""
        mod = _get_process_mod()
        content = "![](sabio://stream/v1?event=tool_call_started&runId=r1)"
        assert mod._is_text_message(content) is False

    def test_run_started_marker(self):
        """run_started stream meta 返回 False。"""
        mod = _get_process_mod()
        content = "![](sabio://stream/v1?event=run_started&runId=r1)"
        assert mod._is_text_message(content) is False

    def test_invalid_json_marker(self):
        """旧 marker 不再作为 stream 协议特殊处理。"""
        mod = _get_process_mod()
        content = "__META:STREAM_EVENT:1\n{not valid json"
        assert mod._is_text_message(content) is True


# ── enqueue_message 测试 ──────────────────────────────────────────────────────

class TestEnqueueMessage:
    @pytest.mark.asyncio
    async def test_enqueue_message_recreates_finished_worker(self):
        """队列仍存在但 worker 已结束时，入队应自动创建新消费者。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        session_id = "direct:user-stale"
        q: asyncio.Queue = asyncio.Queue()
        worker_gate = asyncio.Event()

        async def _finished_worker():
            return None

        async def _replacement_worker(sid, queue, current_client):
            assert sid == session_id
            assert queue is q
            assert current_client is client
            await worker_gate.wait()

        finished_task = asyncio.create_task(_finished_worker())
        await finished_task
        session_mod._session_queues[session_id] = q
        session_mod._session_tasks[session_id] = finished_task

        try:
            with patch.object(session_mod, "session_worker", side_effect=_replacement_worker):
                await session_mod.enqueue_message(_make_direct_msg("user-stale"), client)

            replacement_task = session_mod._session_tasks[session_id]
            assert replacement_task is not finished_task
            assert not replacement_task.done()
            assert q.qsize() == 1
        finally:
            worker_gate.set()
            replacement_task = session_mod._session_tasks.get(session_id)
            if replacement_task is not None:
                await replacement_task
            session_mod._session_queues.pop(session_id, None)
            session_mod._session_tasks.pop(session_id, None)

    @pytest.mark.asyncio
    async def test_enqueue_message_ignores_wfe_completed_receipt(self):
        """WFE completed 回执暂时静默过滤，不创建 session worker。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        session_mod._session_queues.clear()
        session_mod._session_tasks.clear()
        msg = _make_direct_msg(
            content=(
                "[wfe] 回复已成功处理，流程将继续执行。\n\n"
                "![](sabio://wfe/v1?type=task&event=completed&instanceId=inst-1&stepId=task-a&selfName=wfe)"
            )
        )

        with patch("asyncio.create_task") as mock_create_task:
            await session_mod.enqueue_message(msg, client)

        mock_create_task.assert_not_called()
        assert session_mod._session_queues == {}
        assert session_mod._session_tasks == {}

    @pytest.mark.asyncio
    async def test_enqueue_message_keeps_workflow_completed_message(self):
        """工作流级 completed 通知不是节点回执，仍进入正常消息队列。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        session_mod._session_queues.clear()
        session_mod._session_tasks.clear()
        msg = _make_direct_msg(
            content=(
                "[wfe] 工作流执行完成。\n\n"
                "![](sabio://wfe/v1?type=workflow&event=completed&instanceId=inst-1&stepId=&selfName=wfe)"
            )
        )

        with patch.object(session_mod, "session_worker", new=MagicMock()):
            with patch("asyncio.create_task") as mock_create_task:
                mock_create_task.return_value = MagicMock()
                await session_mod.enqueue_message(msg, client)

        mock_create_task.assert_called_once()
        assert "direct:user-1" in session_mod._session_queues

        session_mod._session_queues.clear()
        session_mod._session_tasks.clear()

    @pytest.mark.asyncio
    async def test_enqueue_message_creates_worker(self, direct_msg):
        """首条消息时创建 queue + worker task，_session_tasks 中有对应 task。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()

        # 清空全局状态
        session_mod._session_queues.clear()
        session_mod._session_tasks.clear()

        session_id = f"direct:{direct_msg.from_user}"

        with patch.object(session_mod, "session_worker", new=MagicMock()):
            with patch("asyncio.create_task") as mock_create_task:
                mock_task = MagicMock()
                mock_create_task.return_value = mock_task

                await session_mod.enqueue_message(direct_msg, client)

        assert session_id in session_mod._session_queues
        assert session_id in session_mod._session_tasks

        # 清理
        session_mod._session_queues.clear()
        session_mod._session_tasks.clear()

    @pytest.mark.asyncio
    async def test_enqueue_message_reuses_queue(self, direct_msg):
        """同 session 第二条消息复用队列，不创建新 worker。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        worker_gate = asyncio.Event()

        session_mod._session_queues.clear()
        session_mod._session_tasks.clear()

        session_id = f"direct:{direct_msg.from_user}"

        # 预先塞入一个 queue 和仍在运行的 worker。
        existing_q: asyncio.Queue = asyncio.Queue()
        existing_task = asyncio.create_task(worker_gate.wait())
        session_mod._session_queues[session_id] = existing_q
        session_mod._session_tasks[session_id] = existing_task

        direct_msg2 = _make_direct_msg(user_id=direct_msg.from_user, content="second")

        try:
            with patch("asyncio.create_task") as mock_create_task:
                await session_mod.enqueue_message(direct_msg, client)
                await session_mod.enqueue_message(direct_msg2, client)

            # 活跃 worker 存在时只复用队列，不重复创建消费者。
            mock_create_task.assert_not_called()
            assert existing_q.qsize() == 2
        finally:
            worker_gate.set()
            await existing_task

        session_mod._session_queues.clear()
        session_mod._session_tasks.clear()


# ── session_worker 测试 ───────────────────────────────────────────────────────

class TestSessionWorker:
    @pytest.mark.asyncio
    async def test_shared_agent_runs_are_serialized_across_sessions(self):
        """不同 session 共享同一 Agent 时，process_messages 不得并发执行。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        active_runs = 0
        max_active_runs = 0

        async def mock_process(current_client, messages, lang="en"):
            nonlocal active_runs, max_active_runs
            active_runs += 1
            max_active_runs = max(max_active_runs, active_runs)
            if messages[0].from_user == "user-A":
                first_started.set()
                await release_first.wait()
            active_runs -= 1

        with patch.object(session_mod, "process_messages", side_effect=mock_process):
            first_task = asyncio.create_task(
                session_mod._run_process_with_busy(client, [_make_direct_msg("user-A")], "en")
            )
            await first_started.wait()
            second_task = asyncio.create_task(
                session_mod._run_process_with_busy(client, [_make_direct_msg("user-B")], "en")
            )
            await asyncio.sleep(0)

            assert max_active_runs == 1
            release_first.set()
            await asyncio.gather(first_task, second_task)

        assert max_active_runs == 1

    @pytest.mark.asyncio
    async def test_waiting_agent_run_can_be_cancelled(self):
        """等待共享 Agent 锁的 session 可被新消息调度正常取消。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        second_started = False

        async def mock_process(current_client, messages, lang="en"):
            nonlocal second_started
            if messages[0].from_user == "user-A":
                first_started.set()
                await release_first.wait()
            else:
                second_started = True

        with patch.object(session_mod, "process_messages", side_effect=mock_process):
            first_task = asyncio.create_task(
                session_mod._run_process_with_busy(client, [_make_direct_msg("user-A")], "en")
            )
            await first_started.wait()
            second_task = asyncio.create_task(
                session_mod._run_process_with_busy(client, [_make_direct_msg("user-B")], "en")
            )
            await asyncio.sleep(0)
            second_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await second_task
            release_first.set()
            await first_task

        assert second_started is False

    @pytest.mark.asyncio
    async def test_session_worker_serial(self):
        """同一批已入队消息按原顺序合并推理。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        q: asyncio.Queue = asyncio.Queue()
        order = []

        msg1 = _make_direct_msg("user-1", "msg1")
        msg2 = _make_direct_msg("user-1", "msg2")

        async def mock_process(c, msgs, lang):
            order.extend(m.content for m in msgs)
            raise asyncio.CancelledError()

        await q.put(msg1)
        await q.put(msg2)

        with patch.object(session_mod, "process_messages", side_effect=mock_process), \
             patch.object(session_mod, "_restart_worker_if_needed"):
            try:
                await session_mod.session_worker("direct:user-1", q, client)
            except asyncio.CancelledError:
                pass

        assert order == ["msg1", "msg2"]

    @pytest.mark.asyncio
    async def test_session_worker_concurrent_sessions(self):
        """不同 session 并发处理：两 session worker 同时运行。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()

        started = []

        async def mock_process(c, msgs, lang):
            started.append(msgs[0].from_user)
            raise asyncio.CancelledError()

        q1: asyncio.Queue = asyncio.Queue()
        q2: asyncio.Queue = asyncio.Queue()
        await q1.put(_make_direct_msg("user-A"))
        await q2.put(_make_direct_msg("user-B"))

        with patch.object(session_mod, "process_messages", side_effect=mock_process), \
             patch.object(session_mod, "_restart_worker_if_needed"):
            tasks = [
                asyncio.create_task(session_mod.session_worker("direct:user-A", q1, client)),
                asyncio.create_task(session_mod.session_worker("direct:user-B", q2, client)),
            ]
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=2.0)

        # 两个 session 应都启动了
        assert "user-A" in started
        assert "user-B" in started

    @pytest.mark.asyncio
    async def test_session_worker_non_mention_no_interrupt(self):
        """群聊处理期间收到非@消息不应中断当前处理，只静默入库。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        q: asyncio.Queue = asyncio.Queue()

        # mention 消息触发推理
        mention_msg = ChatMessage(
            id="msg-mention",
            kind="group",
            from_user="user-1",
            from_name="Alice",
            from_kind="person",
            to="group-1",
            content="@agent-test 帮我查一下",
            ts=1700000010,
            group_name="Tech",
        )
        # 非 mention 消息不应中断
        non_mention_msg = ChatMessage(
            id="msg-noise",
            kind="group",
            from_user="user-2",
            from_name="Bob",
            from_kind="person",
            to="group-1",
            content="好的收到",
            ts=1700000011,
            group_name="Tech",
        )

        process_started = asyncio.Event()
        process_gate = asyncio.Event()
        process_cancelled = False

        async def mock_run_process(c, msgs, lang="en"):
            nonlocal process_cancelled
            process_started.set()
            try:
                await process_gate.wait()
            except asyncio.CancelledError:
                process_cancelled = True
                raise

        record_calls = []

        async def mock_record(msg):
            record_calls.extend(m.id for m in msg)

        await q.put(mention_msg)

        with patch.object(session_mod, "_run_process_with_busy", side_effect=mock_run_process), \
             patch.object(session_mod, "record_messages", side_effect=mock_record):
            task = asyncio.create_task(session_mod.session_worker("group:group-1", q, client))
            await process_started.wait()

            # 处理进行中，投入非 mention 消息
            await q.put(non_mention_msg)
            # 让事件循环跑几轮，给 watcher 和 record 时间执行
            await asyncio.sleep(0.05)

            # 处理不应被取消
            assert not process_cancelled, "非@消息不应中断当前处理"
            # 非 mention 消息应已被静默入库
            assert "msg-noise" in record_calls

            # 放行处理完成
            process_gate.set()
            await asyncio.sleep(0.05)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_session_worker_mention_does_interrupt(self):
        """群聊处理期间收到@消息应中断当前处理。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        q: asyncio.Queue = asyncio.Queue()

        mention_msg1 = ChatMessage(
            id="msg-m1",
            kind="group",
            from_user="user-1",
            from_name="Alice",
            from_kind="person",
            to="group-1",
            content="@agent-test 第一个问题",
            ts=1700000010,
            group_name="Tech",
        )
        mention_msg2 = ChatMessage(
            id="msg-m2",
            kind="group",
            from_user="user-3",
            from_name="Charlie",
            from_kind="person",
            to="group-1",
            content="@agent-test 第二个问题",
            ts=1700000012,
            group_name="Tech",
        )

        process_started = asyncio.Event()
        process_cancelled = False

        async def mock_run_process(c, msgs, lang="en"):
            nonlocal process_cancelled
            process_started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                process_cancelled = True
                raise

        await q.put(mention_msg1)

        with patch.object(session_mod, "_run_process_with_busy", side_effect=mock_run_process), \
             patch.object(session_mod, "record_messages", new=AsyncMock()), \
             patch.object(session_mod, "_restart_worker_if_needed"):
            task = asyncio.create_task(session_mod.session_worker("group:group-1", q, client))
            await process_started.wait()

            # 投入 mention 消息，应触发中断
            await q.put(mention_msg2)
            await asyncio.sleep(0.05)

            assert process_cancelled, "@消息应中断当前处理"
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_session_worker_cancel_mid_process(self):
        """process_message 被 cancel 后，_restart_worker_if_needed 被调用。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        q: asyncio.Queue = asyncio.Queue()
        await q.put(_make_direct_msg("user-1"))

        async def _raise_cancel(c, msgs, lang):
            raise asyncio.CancelledError()

        restart_called = []

        def mock_restart(sid, qq, cl):
            restart_called.append(sid)

        with patch.object(session_mod, "process_messages", side_effect=_raise_cancel), \
             patch.object(session_mod, "_restart_worker_if_needed", side_effect=mock_restart):
            await session_mod.session_worker("direct:user-1", q, client)

        assert "direct:user-1" in restart_called


# ── record_group_message 测试 ─────────────────────────────────────────────────

class TestRecordGroupMessage:
    @pytest.mark.asyncio
    async def test_record_group_message_text(self, group_msg_no_mention):
        """普通文本消息写入 session（_upsert_run_to_session 被调用）。"""
        process_mod = _get_process_mod()
        mock_agent = MagicMock()
        mock_agent.id   = "agent-test"
        mock_agent.name = "TestAgent"
        mock_agent.db   = None
        mock_agent.team_id = None
        mock_agent.workflow_id = None

        with patch.object(process_mod, "get_agent", return_value=mock_agent), \
             patch.object(process_mod, "_upsert_run_to_session", new=AsyncMock()) as mock_upsert:
            await process_mod.record_messages([group_msg_no_mention])

        mock_upsert.assert_called_once()

    @pytest.mark.asyncio
    async def test_record_group_message_content_delta(self):
        """event=content_delta 的 stream meta 写入 session。"""
        process_mod = _get_process_mod()
        mock_agent = MagicMock()
        mock_agent.id   = "agent-test"
        mock_agent.name = "TestAgent"
        mock_agent.db   = None
        mock_agent.team_id = None
        mock_agent.workflow_id = None

        msg = _make_group_msg(content="hi\n\n![](sabio://stream/v1?event=content_delta&runId=r1)")

        with patch.object(process_mod, "get_agent", return_value=mock_agent), \
             patch.object(process_mod, "_upsert_run_to_session", new=AsyncMock()) as mock_upsert:
            await process_mod.record_messages([msg])

        mock_upsert.assert_called_once()

    @pytest.mark.asyncio
    async def test_record_group_message_skip_tool_call(self):
        """工具调用类 stream meta 不写入 session。"""
        process_mod = _get_process_mod()

        msg = _make_group_msg(content="![](sabio://stream/v1?event=tool_call_started&runId=r1)")

        with patch.object(process_mod, "_upsert_run_to_session", new=AsyncMock()) as mock_upsert:
            await process_mod.record_messages([msg])

        mock_upsert.assert_not_called()

    @pytest.mark.asyncio
    async def test_record_group_message_skip_run_started(self):
        """run_started stream meta 不写入 session。"""
        process_mod = _get_process_mod()

        msg = _make_group_msg(content="![](sabio://stream/v1?event=run_started&runId=r1)")

        with patch.object(process_mod, "_upsert_run_to_session", new=AsyncMock()) as mock_upsert:
            await process_mod.record_messages([msg])

        mock_upsert.assert_not_called()


# ── _restart_worker_if_needed 测试 ────────────────────────────────────────────

class TestRestartWorker:
    @pytest.mark.asyncio
    async def test_restart_worker_with_pending(self):
        """队列有消息时重建 worker task。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        q: asyncio.Queue = asyncio.Queue()
        await q.put(_make_direct_msg("user-1"))

        session_mod._session_tasks.pop("direct:user-1", None)

        with patch("asyncio.create_task") as mock_ct:
            mock_task = MagicMock()
            mock_ct.return_value = mock_task

            session_mod._restart_worker_if_needed("direct:user-1", q, client)

        assert "direct:user-1" in session_mod._session_tasks
        mock_ct.assert_called_once()
        mock_ct.call_args.args[0].close()

        session_mod._session_queues.pop("direct:user-1", None)
        session_mod._session_tasks.pop("direct:user-1", None)

    def test_restart_worker_empty_queue(self):
        """队列为空时清除 session 状态（_session_queues 中无该 session）。"""
        session_mod = _get_session_mod()
        client = _make_mock_client()
        q: asyncio.Queue = asyncio.Queue()  # 空队列

        sid = "direct:user-empty"
        session_mod._session_queues[sid] = q

        session_mod._restart_worker_if_needed(sid, q, client)

        assert sid not in session_mod._session_queues
        assert sid not in session_mod._session_tasks


async def test_failed_interrupt_record_does_not_mark_read(monkeypatch):
    session = _get_session_mod()
    client = _make_mock_client()
    q = asyncio.Queue()
    q.put_nowait(_make_direct_msg(content="interrupt"))
    monkeypatch.setattr(session, "record_messages", AsyncMock(side_effect=RuntimeError("write failed")))

    async def running(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(session, "_run_process_with_busy", running)
    with pytest.raises(RuntimeError, match="write failed"):
        await session._process_batch("direct:user-1", q, client, [_make_direct_msg()])
    client.sessions.mark_read.assert_not_called()


async def test_clear_waits_for_active_run_and_defers_new_message(monkeypatch):
    session = _get_session_mod()
    client = _make_mock_client()
    sid = "direct:clear-case"
    started, cancelled, deleting, release, done = (asyncio.Event() for _ in range(5))
    order = []

    async def process(c, msgs, lang):
        order.append(msgs[0].content)
        if msgs[0].content == "old":
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        else:
            done.set()

    async def delete(db, session_id, user_id):
        assert cancelled.is_set()
        deleting.set()
        await release.wait()
        order.append("clear")
        return True

    monkeypatch.setattr(session, "_run_process_with_busy", process)
    monkeypatch.setattr(session, "clear_history", delete)
    monkeypatch.setattr(session, "get_db", MagicMock())
    await session.enqueue_message(_make_direct_msg("clear-case", "old"), client)
    await asyncio.wait_for(started.wait(), 2)
    clearing = asyncio.create_task(session.clear_session(sid, "clear-case", client))
    await asyncio.wait_for(deleting.wait(), 2)
    await session.enqueue_message(_make_direct_msg("clear-case", "new"), client)
    assert session.get_session_task(sid) is None
    release.set()
    assert await clearing
    await asyncio.wait_for(done.wait(), 2)
    worker = session.get_session_task(sid)
    worker.cancel()
    await worker
    assert order == ["old", "clear", "new"]
