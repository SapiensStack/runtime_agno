"""
test_stream_buffer.py — agent/stream_buffer.py 单元测试

覆盖：
  - is_marker：stream meta 消息识别
  - handle_marker：content_delta 累积 / run_completed 拼接 / 其他事件忽略
"""
from __future__ import annotations

import sys
import importlib

import pytest


def _get_mod():
    if "agent.stream_buffer" in sys.modules:
        mod = sys.modules["agent.stream_buffer"]
        # 每次测试前清空 buffer，避免 state 污染
        mod._buffers.clear()
        return mod
    return importlib.import_module("agent.stream_buffer")


def _make_marker(event_type: str, run_id: str = "run-1", data: dict | None = None) -> str:
    fields = [f"event={event_type}", f"runId={run_id}"]
    for key, value in (data or {}).items():
        if event_type == "content_delta" and key == "delta":
            continue
        fields.append(f"{key}={value}")
    meta = f"![](sabio://stream/v1?{'&'.join(fields)})"
    if event_type == "content_delta":
        return f"{data.get('delta', '') if data else ''}\n\n{meta}"
    return meta


# ── is_marker ──────────────────────────────────────────────────────────────────

class TestIsMarker:
    def test_true_for_marker(self):
        mod = _get_mod()
        assert mod.is_marker(_make_marker("content_delta")) is True

    def test_false_for_plain_text(self):
        mod = _get_mod()
        assert mod.is_marker("hello world") is False

    def test_false_for_empty(self):
        mod = _get_mod()
        assert mod.is_marker("") is False

    def test_false_for_prefix_substring(self):
        mod = _get_mod()
        # 旧 marker 前缀不再作为 stream 协议识别。
        assert mod.is_marker("__META:STREAM_EVENT") is False


# ── handle_marker ──────────────────────────────────────────────────────────────

class TestHandleMarker:
    def test_content_delta_returns_none(self):
        """content_delta 追加 buffer，返回 None。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("content_delta", run_id="r1", data={"delta": "hello"}),
            from_user="agent-a", kind="direct", to="agent-b",
        )
        assert result is None
        assert "r1" in mod._buffers
        assert mod._buffers["r1"]["chunks"] == ["hello"]

    def test_content_delta_accumulates(self):
        """多个 content_delta 依次追加到同一 run_id buffer。"""
        mod = _get_mod()
        mod.handle_marker(
            _make_marker("content_delta", run_id="r2", data={"delta": "foo"}),
            from_user="a", kind="direct", to="b",
        )
        mod.handle_marker(
            _make_marker("content_delta", run_id="r2", data={"delta": " bar"}),
            from_user="a", kind="direct", to="b",
        )
        assert mod._buffers["r2"]["chunks"] == ["foo", " bar"]

    def test_run_completed_returns_full_content(self):
        """run_completed 返回拼接内容 tuple，清空 buffer。"""
        mod = _get_mod()
        mod.handle_marker(
            _make_marker("content_delta", run_id="r3", data={"delta": "hello "}),
            from_user="agent-a", kind="group", to="group-1",
        )
        mod.handle_marker(
            _make_marker("content_delta", run_id="r3", data={"delta": "world"}),
            from_user="agent-a", kind="group", to="group-1",
        )
        result = mod.handle_marker(
            _make_marker("run_completed", run_id="r3"),
            from_user="agent-a", kind="group", to="group-1",
        )
        assert result is not None
        from_user, kind, to, full_content = result
        assert from_user == "agent-a"
        assert kind == "group"
        assert to == "group-1"
        assert full_content == "hello world"
        # buffer 已清空
        assert "r3" not in mod._buffers

    def test_run_completed_empty_buffer_returns_none(self):
        """run_completed 但 buffer 为空（未收到任何 content_delta），返回 None。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("run_completed", run_id="r-empty"),
            from_user="a", kind="direct", to="b",
        )
        assert result is None

    def test_run_started_ignored(self):
        """run_started 返回 None，不影响 buffer。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("run_started", run_id="r4"),
            from_user="a", kind="direct", to="b",
        )
        assert result is None
        assert "r4" not in mod._buffers

    def test_tool_call_started_ignored(self):
        """tool_call_started 返回 None。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("tool_call_started", run_id="r5"),
            from_user="a", kind="direct", to="b",
        )
        assert result is None

    def test_tool_call_completed_ignored(self):
        """tool_call_completed 返回 None。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("tool_call_completed", run_id="r6"),
            from_user="a", kind="direct", to="b",
        )
        assert result is None

    def test_run_error_ignored(self):
        """run_error 返回 None。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("run_error", run_id="r7"),
            from_user="a", kind="direct", to="b",
        )
        assert result is None

    def test_reasoning_delta_ignored(self):
        """reasoning_delta 返回 None。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("reasoning_delta", run_id="r8"),
            from_user="a", kind="direct", to="b",
        )
        assert result is None

    def test_invalid_json_returns_none(self):
        """非 stream meta 返回 None，不抛异常。"""
        mod = _get_mod()
        result = mod.handle_marker(
            "![](sabio://wfe/v1?event=dispatch)",
            from_user="a", kind="direct", to="b",
        )
        assert result is None

    def test_empty_delta_skipped(self):
        """content_delta data.delta 为空字符串时跳过，不入 buffer。"""
        mod = _get_mod()
        result = mod.handle_marker(
            _make_marker("content_delta", run_id="r9", data={"delta": ""}),
            from_user="a", kind="direct", to="b",
        )
        assert result is None
        assert "r9" not in mod._buffers

    def test_multiple_run_ids_independent(self):
        """不同 run_id 的 buffer 互不干扰。"""
        mod = _get_mod()
        mod.handle_marker(
            _make_marker("content_delta", run_id="ra", data={"delta": "A"}),
            from_user="a", kind="direct", to="b",
        )
        mod.handle_marker(
            _make_marker("content_delta", run_id="rb", data={"delta": "B"}),
            from_user="a", kind="direct", to="b",
        )
        result_a = mod.handle_marker(
            _make_marker("run_completed", run_id="ra"),
            from_user="a", kind="direct", to="b",
        )
        assert result_a is not None
        assert result_a[3] == "A"
        # rb buffer 仍然存在
        assert "rb" in mod._buffers
        assert mod._buffers["rb"]["chunks"] == ["B"]
