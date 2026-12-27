"""MCP 调试日志脱敏逻辑测试。"""
from __future__ import annotations

import hashlib

from agent.mcp_debug import sanitize_headers


def test_sanitize_headers_uses_length_and_fingerprint_for_authorization():
    """Authorization 不泄露原值，并提供可精确比对的稳定指纹。"""
    authorization = "Bearer plane_api_example"
    fingerprint = hashlib.sha256(authorization.encode("utf-8")).hexdigest()[:12]

    sanitized = sanitize_headers({"Authorization": authorization, "X-Workspace-slug": "root"})

    assert sanitized == {
        "Authorization": f"<redacted len={len(authorization)} sha256={fingerprint}>",
        "X-Workspace-slug": "root",
    }
    assert authorization not in sanitized["Authorization"]


def test_sanitize_headers_distinguishes_same_prefix_and_suffix():
    """前后字符相同但中间不同的凭证必须产生不同指纹。"""
    first = sanitize_headers({"Authorization": "Bearer plane_api_alpha30e9"})
    second = sanitize_headers({"Authorization": "Bearer plane_api_bravo30e9"})

    assert first["Authorization"] != second["Authorization"]
