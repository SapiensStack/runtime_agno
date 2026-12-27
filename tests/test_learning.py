"""
test_learning.py — Learning 异步队列测试

覆盖 agent/learning.py 中：
  - enqueue_learning
  - _learning_consumer
  - _build_learning_machine
"""
from __future__ import annotations

import asyncio
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ── helpers ────────────────────────────────────────────────────────────────────

def _get_mod():
    import importlib
    if "agent.learning" in sys.modules:
        return sys.modules["agent.learning"]
    return importlib.import_module("agent.learning")


# ── enqueue_learning 测试 ─────────────────────────────────────────────────────

class TestEnqueueLearning:
    @pytest.mark.asyncio
    async def test_enqueue_learning_disabled(self, monkeypatch):
        """LEARNING_ENABLED=False 时入队无效，队列保持为空。"""
        mod = _get_mod()
        q: asyncio.Queue = asyncio.Queue()
        mod._learning_queue = q
        monkeypatch.setattr(mod, "LEARNING_ENABLED", False)
        monkeypatch.setattr(mod, "_learning_machine", MagicMock())

        await mod.enqueue_learning(
            messages=[MagicMock()],
            user_id="user-1",
            session_id="direct:user-1",
        )

        assert q.qsize() == 0

    @pytest.mark.asyncio
    async def test_enqueue_learning_no_machine(self, monkeypatch):
        """_learning_machine=None 时入队无效，即使 LEARNING_ENABLED=True。"""
        mod = _get_mod()
        q: asyncio.Queue = asyncio.Queue()
        mod._learning_queue = q
        monkeypatch.setattr(mod, "LEARNING_ENABLED", True)
        monkeypatch.setattr(mod, "_learning_machine", None)

        await mod.enqueue_learning(
            messages=[MagicMock()],
            user_id="user-1",
            session_id="direct:user-1",
        )

        assert q.qsize() == 0

    @pytest.mark.asyncio
    async def test_enqueue_learning_normal(self, monkeypatch):
        """正常入队：队列 qsize=1，payload 字段正确。"""
        mod = _get_mod()
        q: asyncio.Queue = asyncio.Queue()
        mod._learning_queue = q
        monkeypatch.setattr(mod, "LEARNING_ENABLED", True)
        monkeypatch.setattr(mod, "_learning_machine", MagicMock())

        mock_msg = MagicMock()
        await mod.enqueue_learning(
            messages=[mock_msg],
            user_id="user-1",
            session_id="direct:user-1",
        )

        assert q.qsize() == 1
        task = q.get_nowait()
        assert task["user_id"] == "user-1"
        assert task["session_id"] == "direct:user-1"
        assert mock_msg in task["messages"]


# ── _learning_consumer 测试 ──────────────────────────────────────────────────

class TestLearningConsumer:
    @pytest.mark.asyncio
    async def test_learning_consumer_calls_aprocess(self, monkeypatch):
        """consumer 取出任务后调用 aprocess，参数正确。"""
        mod = _get_mod()
        q: asyncio.Queue = asyncio.Queue()
        mock_machine = MagicMock()
        mock_machine.aprocess = AsyncMock()
        mod._learning_queue = q
        monkeypatch.setattr(mod, "_learning_machine", mock_machine)
        monkeypatch.setattr(mod, "AGENT_ID", "agent-test")

        mock_msg = MagicMock()
        await q.put({
            "messages":   [mock_msg],
            "user_id":    "user-1",
            "session_id": "direct:user-1",
        })

        # consumer 处理一条任务后退出
        consumer = asyncio.create_task(mod._learning_consumer())
        await asyncio.sleep(0.1)  # 让 consumer 跑起来
        consumer.cancel()
        try:
            await consumer
        except asyncio.CancelledError:
            pass

        mock_machine.aprocess.assert_called_once_with(
            messages=[mock_msg],
            user_id="user-1",
            session_id="direct:user-1",
            agent_id="agent-test",
        )

    @pytest.mark.asyncio
    async def test_learning_consumer_empty_messages(self, monkeypatch):
        """messages 为空时跳过 aprocess。"""
        mod = _get_mod()
        q: asyncio.Queue = asyncio.Queue()
        mock_machine = MagicMock()
        mock_machine.aprocess = AsyncMock()
        mod._learning_queue = q
        monkeypatch.setattr(mod, "_learning_machine", mock_machine)

        await q.put({
            "messages":   [],   # 空
            "user_id":    "user-1",
            "session_id": "direct:user-1",
        })

        consumer = asyncio.create_task(mod._learning_consumer())
        await asyncio.sleep(0.1)
        consumer.cancel()
        try:
            await consumer
        except asyncio.CancelledError:
            pass

        mock_machine.aprocess.assert_not_called()

    @pytest.mark.asyncio
    async def test_learning_consumer_aprocess_exception(self, monkeypatch):
        """aprocess 抛异常时消费者不退出，继续运行（不 crash）。"""
        mod = _get_mod()
        q: asyncio.Queue = asyncio.Queue()
        mock_machine = MagicMock()
        mock_machine.aprocess = AsyncMock(side_effect=RuntimeError("LLM 失败"))
        mod._learning_queue = q
        monkeypatch.setattr(mod, "_learning_machine", mock_machine)
        monkeypatch.setattr(mod, "AGENT_ID", "agent-test")

        # 放两条任务
        for _ in range(2):
            await q.put({
                "messages":   [MagicMock()],
                "user_id":    "user-1",
                "session_id": "direct:user-1",
            })

        consumer = asyncio.create_task(mod._learning_consumer())
        await asyncio.sleep(0.2)  # 等两条都处理完（即使失败）
        consumer.cancel()
        try:
            await consumer
        except asyncio.CancelledError:
            pass

        # aprocess 被调用两次（consumer 没有在第一次异常后退出）
        assert mock_machine.aprocess.call_count == 2

    @pytest.mark.asyncio
    async def test_learning_consumer_cancel(self, monkeypatch):
        """consumer 被 cancel 时干净退出，无异常抛出。"""
        mod = _get_mod()
        q: asyncio.Queue = asyncio.Queue()
        mod._learning_queue = q
        monkeypatch.setattr(mod, "_learning_machine", MagicMock())

        consumer = asyncio.create_task(mod._learning_consumer())
        await asyncio.sleep(0.05)
        consumer.cancel()

        # 不应抛出非 CancelledError 的异常
        try:
            await consumer
        except asyncio.CancelledError:
            pass  # 正常


# ── _build_learning_machine 测试 ─────────────────────────────────────────────

class TestBuildLearningMachine:
    def test_build_learning_machine_disabled(self, monkeypatch):
        """LEARNING_ENABLED=False 返回 None。"""
        mod = _get_mod()
        monkeypatch.setattr(mod, "LEARNING_ENABLED", False)
        result = mod._build_learning_machine()
        assert result is None

    def test_build_learning_machine_enabled(self, monkeypatch):
        """LEARNING_ENABLED=True 返回 LearningMachine 实例。"""
        from agno.learn.machine import LearningMachine

        mod = _get_mod()
        monkeypatch.setattr(mod, "LEARNING_ENABLED", True)
        monkeypatch.setattr(mod, "LEARNING_MODEL", "openai:gpt-4o-mini")
        monkeypatch.setattr(mod, "LEARNING_API_KEY", "test-key")

        mock_db = MagicMock()
        mock_model = MagicMock()

        import agent.builder as builder_mod
        with patch.object(builder_mod, "get_db", return_value=mock_db), \
             patch.object(builder_mod, "_build_model", return_value=mock_model), \
             patch("agent.learning.LearningMachine") as MockLM:
            MockLM.return_value = MagicMock(spec=LearningMachine)
            result = mod._build_learning_machine()

        assert result is not None
        MockLM.assert_called_once()