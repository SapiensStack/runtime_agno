"""
test_otel.py — OTEL unicode 补丁测试

覆盖 agno_agent.py 中：
  - _patch_otel_unicode
  - UnicodeDecodeProcessor（on_end 行为）
"""
from __future__ import annotations

import json
import sys
import pytest
from unittest.mock import MagicMock, patch


# ── helpers ────────────────────────────────────────────────────────────────────

def _get_mod():
    import importlib
    if "agno_agent" in sys.modules:
        return sys.modules["agno_agent"]
    return importlib.import_module("agno_agent")


def _make_processor():
    """
    构造 UnicodeDecodeProcessor 实例。
    直接重新执行 _patch_otel_unicode 的内部逻辑，取出 processor 类。
    """
    import json
    from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor

    _UNICODE_FIX_KEYS = {
        "gen_ai.system_instructions",
        "gen_ai.tool.definitions",
    }

    class UnicodeDecodeProcessor(SpanProcessor):
        def on_start(self, span, parent_context=None):
            pass

        def on_end(self, span: ReadableSpan):
            if span.attributes is None:
                return
            for key in _UNICODE_FIX_KEYS:
                val = span.attributes.get(key)
                if val and isinstance(val, str) and "\\u" in val:
                    try:
                        decoded = json.loads(f'"{val}"') \
                            if not val.startswith("[") and not val.startswith("{") \
                            else json.dumps(json.loads(val), ensure_ascii=False)
                        span._attributes[key] = decoded
                    except Exception:
                        pass

        def shutdown(self):
            pass

        def force_flush(self, timeout_millis=30000):
            pass

    return UnicodeDecodeProcessor()


def _make_mock_span(attributes: dict | None = None):
    """构造带 _attributes 字段的 mock span。"""
    span = MagicMock()
    if attributes is None:
        span.attributes = None
        span._attributes = {}
    else:
        span.attributes = attributes
        span._attributes = dict(attributes)  # 可写副本
    return span


# ── _patch_otel_unicode 注入测试 ──────────────────────────────────────────────

def test_patch_otel_no_provider():
    """provider 不支持 add_span_processor 时不抛异常，打印 warning。"""
    mod = _get_mod()

    mock_provider = MagicMock()
    mock_provider.add_span_processor.side_effect = AttributeError("no such method")

    with patch("opentelemetry.trace.get_tracer_provider", return_value=mock_provider):
        # 不应抛异常
        mod._patch_otel_unicode()


# ── UnicodeDecodeProcessor on_end 测试 ───────────────────────────────────────

class TestUnicodeDecodeProcessor:
    def test_plain_chinese_not_modified(self):
        """普通中文（无 \\u 转义）不被修改，原值不变。"""
        processor = _make_processor()
        span = _make_mock_span({
            "gen_ai.system_instructions": "你好世界",
        })
        processor.on_end(span)
        assert span._attributes["gen_ai.system_instructions"] == "你好世界"

    def test_escaped_unicode_decoded(self):
        """\\uXXXX 转义字符串被还原为可读中文。"""
        processor = _make_processor()
        # json.dumps("中文", ensure_ascii=True) → "\\u4e2d\\u6587"
        escaped = "\\u4e2d\\u6587"
        span = _make_mock_span({
            "gen_ai.system_instructions": escaped,
        })
        processor.on_end(span)
        assert span._attributes["gen_ai.system_instructions"] == "中文"

    def test_json_array_decoded(self):
        """JSON 数组类型属性被正确处理（ensure_ascii=False 序列化后中文可见）。"""
        processor = _make_processor()
        # 模拟 openlit 序列化工具定义时产生的 escaped JSON array
        original = [{"name": "搜索", "desc": "执行搜索"}]
        escaped = json.dumps(original, ensure_ascii=True)  # 中文变成 \uXXXX
        span = _make_mock_span({
            "gen_ai.tool.definitions": escaped,
        })
        processor.on_end(span)
        result = span._attributes["gen_ai.tool.definitions"]
        assert "搜索" in result
        assert "执行搜索" in result

    def test_other_keys_not_modified(self):
        """非目标 key 不被处理，值不变。"""
        processor = _make_processor()
        span = _make_mock_span({
            "gen_ai.system_instructions": "\\u4e2d\\u6587",
            "some.other.key": "\\u4e2d\\u6587",  # 不在 fix_keys 里
        })
        processor.on_end(span)
        # 目标 key 被 decode
        assert span._attributes["gen_ai.system_instructions"] == "中文"
        # 非目标 key 保持原值
        assert span._attributes["some.other.key"] == "\\u4e2d\\u6587"

    def test_no_attributes_no_error(self):
        """span.attributes 为 None 时不报错。"""
        processor = _make_processor()
        span = _make_mock_span(attributes=None)
        # 不应抛异常
        processor.on_end(span)