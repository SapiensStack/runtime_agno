"""
test_config.py — config.py 配置读取逻辑测试

覆盖：
  - _require_env
  - DB_URL 拼接
  - LEARNING_* 配置 fallback 和开关值
  - CATCH_UP_UNREAD_* 默认值和覆盖值
"""
from __future__ import annotations

import importlib
import os
import sys

import pytest


# ── helpers ──────────────────────────────────────────────────────────────────

def _reload_config(monkeypatch, extra_env: dict | None = None):
    """
    重新 import config，使模块级配置语句重新执行。
    config.py 无外部重型依赖，直接 reload 即可。
    """
    if extra_env:
        for k, v in extra_env.items():
            monkeypatch.setenv(k, v)

    if "config" in sys.modules:
        del sys.modules["config"]

    return importlib.import_module("config")


# ── test_require_env ─────────────────────────────────────────────────────────

def test_require_env_present(monkeypatch):
    """环境变量存在时返回对应值。"""
    monkeypatch.setenv("AGNO_TEAMCHAT_SERVER_URL", "http://example.com")

    cfg = _reload_config(monkeypatch)
    assert cfg._require_env("AGNO_TEAMCHAT_SERVER_URL") == "http://example.com"


def test_require_env_missing(monkeypatch):
    """环境变量缺失时 import config 本身就 raise RuntimeError，消息含变量名。"""
    monkeypatch.delenv("AGNO_TEAMCHAT_SERVER_URL", raising=False)

    # config 模块级会立即调用 _require_env，缺失时 import 就报错
    if "config" in sys.modules:
        del sys.modules["config"]
    with pytest.raises(RuntimeError, match="AGNO_TEAMCHAT_SERVER_URL"):
        importlib.import_module("config")


def test_require_env_empty_string(monkeypatch):
    """环境变量为空字符串时 import config 本身就 raise RuntimeError。"""
    monkeypatch.setenv("AGNO_TEAMCHAT_SERVER_URL", "")

    if "config" in sys.modules:
        del sys.modules["config"]
    with pytest.raises(RuntimeError):
        importlib.import_module("config")


# ── test_db_url ───────────────────────────────────────────────────────────────

def test_db_url_format(monkeypatch):
    """管理连接和业务连接共用 Psycopg 3，保留密码特殊字符。"""
    monkeypatch.setenv("AGNO_DB_USER",           "myuser")
    monkeypatch.setenv("AGNO_DB_PASSWORD",        "my@pass:/#%")
    monkeypatch.setenv("AGNO_DB_HOST",            "db.example.com")
    monkeypatch.setenv("AGNO_DB_PORT",            "5433")
    monkeypatch.setenv("AGNO_TEAMCHAT_AGENT_ID",  "my-agent")

    cfg = _reload_config(monkeypatch)
    assert cfg.DB_URL.drivername == "postgresql+psycopg"
    assert cfg.DB_URL.username == "myuser"
    assert cfg.DB_URL.password == "my@pass:/#%"
    assert cfg.DB_URL.host == "db.example.com"
    assert cfg.DB_URL.port == 5433
    assert cfg.DB_URL.database == "my-agent"


# ── test_learning ─────────────────────────────────────────────────────────────

def test_learning_defaults(monkeypatch):
    """AGNO_LEARNING_* 未设置时 fallback 到主模型配置。"""
    monkeypatch.setenv("AGNO_API_KEY", "main-key")
    monkeypatch.setenv("AGNO_MODEL",   "openai:gpt-4o")
    monkeypatch.delenv("AGNO_LEARNING_API_KEY", raising=False)
    monkeypatch.delenv("AGNO_LEARNING_MODEL",   raising=False)

    cfg = _reload_config(monkeypatch)
    assert cfg.LEARNING_API_KEY == "main-key"
    assert cfg.LEARNING_MODEL   == "openai:gpt-4o"


def test_llm_base_url_optional(monkeypatch):
    """AGNO_LLM_BASE_URL 未设置时默认为空字符串。"""
    monkeypatch.delenv("AGNO_LLM_BASE_URL", raising=False)
    cfg = _reload_config(monkeypatch)
    assert cfg.LLM_BASE_URL == ""


def test_llm_base_url(monkeypatch):
    """读取自建 LLM 服务 base_url。"""
    monkeypatch.setenv("AGNO_LLM_BASE_URL", "https://llm.example.com/v1")
    cfg = _reload_config(monkeypatch)
    assert cfg.LLM_BASE_URL == "https://llm.example.com/v1"


def test_llm_reasoning_effort_optional(monkeypatch):
    """AGNO_LLM_REASONING_EFFORT 未设置时不向兼容服务传递该参数。"""
    monkeypatch.delenv("AGNO_LLM_REASONING_EFFORT", raising=False)
    cfg = _reload_config(monkeypatch)
    assert cfg.LLM_REASONING_EFFORT is None


def test_llm_reasoning_effort(monkeypatch):
    """读取自建 LLM 服务的 reasoning_effort。"""
    monkeypatch.setenv("AGNO_LLM_REASONING_EFFORT", "none")
    cfg = _reload_config(monkeypatch)
    assert cfg.LLM_REASONING_EFFORT == "none"


@pytest.mark.parametrize("value", ["1", "true", "yes", "True", "YES", "TRUE"])
def test_learning_enabled_values(monkeypatch, value):
    """LEARNING_ENABLED 识别 1/true/yes（大小写不敏感）为 True。"""
    monkeypatch.setenv("AGNO_LEARNING_ENABLED", value)
    cfg = _reload_config(monkeypatch)
    assert cfg.LEARNING_ENABLED is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "", "maybe"])
def test_learning_disabled_values(monkeypatch, value):
    """LEARNING_ENABLED 其他值为 False。"""
    monkeypatch.setenv("AGNO_LEARNING_ENABLED", value)
    cfg = _reload_config(monkeypatch)
    assert cfg.LEARNING_ENABLED is False


# ── test_catch_up_unread ─────────────────────────────────────────────────────

def test_catch_up_unread_defaults(monkeypatch):
    """未配置时关闭未读消息追赶，并保留原有处理参数默认值。"""
    for key in (
        "AGNO_CATCH_UP_UNREAD_ENABLED",
        "AGNO_CATCH_UP_UNREAD_MAX_AGE_MS",
        "AGNO_CATCH_UP_UNREAD_MAX_PER_SESSION",
        "AGNO_CATCH_UP_UNREAD_CONCURRENCY",
    ):
        monkeypatch.delenv(key, raising=False)

    cfg = _reload_config(monkeypatch)
    assert cfg.CATCH_UP_UNREAD_ENABLED is False
    assert cfg.CATCH_UP_UNREAD_MAX_AGE_MS == 3_600_000
    assert cfg.CATCH_UP_UNREAD_MAX_PER_SESSION == 100
    assert cfg.CATCH_UP_UNREAD_CONCURRENCY == 2


def test_catch_up_unread_overrides(monkeypatch):
    """未读消息追赶参数可通过环境变量覆盖。"""
    cfg = _reload_config(monkeypatch, {
        "AGNO_CATCH_UP_UNREAD_ENABLED": "true",
        "AGNO_CATCH_UP_UNREAD_MAX_AGE_MS": "60000",
        "AGNO_CATCH_UP_UNREAD_MAX_PER_SESSION": "20",
        "AGNO_CATCH_UP_UNREAD_CONCURRENCY": "4",
    })
    assert cfg.CATCH_UP_UNREAD_ENABLED is True
    assert cfg.CATCH_UP_UNREAD_MAX_AGE_MS == 60_000
    assert cfg.CATCH_UP_UNREAD_MAX_PER_SESSION == 20
    assert cfg.CATCH_UP_UNREAD_CONCURRENCY == 4
