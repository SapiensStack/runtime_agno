"""
agent/otel.py — OTEL unicode 补丁

修复 openlit 将中文序列化为 unicode 转义（\\uXXXX）的问题。
openlit 在写入 gen_ai.system_instructions 等字段时使用了默认 json.dumps()
（ensure_ascii=True），导致中文字符被转义。
注入一个 SpanProcessor，在每个 span 结束时将指定属性的 unicode 转义 decode
回原始中文，不需要修改 openlit 源码。
"""

import json
import logging

logger = logging.getLogger(__name__)


def patch_otel_unicode() -> None:
    """
    向 OTEL TracerProvider 注入 UnicodeDecodeProcessor。

    调用时机：openlit.init() 之后立即调用，确保 TracerProvider 已完成初始化。
    失败时记录 warning 但不抛异常（非致命）。
    """
    from opentelemetry import trace
    from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor

    # 需要 decode 的属性键列表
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
                        # json.loads 可以将 \uXXXX 转义还原为 unicode 字符
                        decoded = (
                            json.loads(f'"{val}"')
                            if not val.startswith("[") and not val.startswith("{")
                            else json.dumps(json.loads(val), ensure_ascii=False)
                        )
                        # OTEL span attributes 是 MappingProxy，需通过内部字段修改
                        span._attributes[key] = decoded  # type: ignore[index]
                    except Exception:
                        pass

        def shutdown(self):
            pass

        def force_flush(self, timeout_millis=30000):
            pass

    provider = trace.get_tracer_provider()
    try:
        provider.add_span_processor(UnicodeDecodeProcessor())  # type: ignore[attr-defined]
        logger.info("OTEL unicode decode processor 注入成功")
    except Exception as e:
        logger.warning(f"OTEL unicode decode processor 注入失败（非致命）: {e}")