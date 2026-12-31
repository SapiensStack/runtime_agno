"""
test_builder.py — Agent 构建逻辑测试

覆盖 agent/builder.py 中：
  - _build_model
  - get_agent / get_db
  - ensure_database
"""
from __future__ import annotations

import importlib
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ── _build_model 测试 ──────────────────────────────────────────────────────────

class TestBuildModel:
    """直接测试 _build_model 函数，不依赖模块重载。"""

    def _get_build_model(self):
        """从 agent.builder 取出 _build_model 函数。"""
        if "agent.builder" in sys.modules:
            m = sys.modules["agent.builder"]
        else:
            m = importlib.import_module("agent.builder")
        return m._build_model

    def test_build_model_without_colon(self):
        """model_str 不含冒号时直接返回字符串。"""
        _build_model = self._get_build_model()
        result = _build_model("gpt-4o", "key")
        assert result == "gpt-4o"

    def test_build_model_unknown_provider(self):
        """未知 provider 返回原始字符串，不抛异常。"""
        _build_model = self._get_build_model()
        result = _build_model("unknown:model-x", "key")
        assert result == "unknown:model-x"

    def test_build_model_import_error(self, monkeypatch):
        """provider 依赖未安装时（ImportError）降级返回字符串。"""
        _build_model = self._get_build_model()

        # 让 agno.models.openai 不可用
        with patch.dict("sys.modules", {"agno.models.openai": None}):
            result = _build_model("openai:gpt-4o", "key")
        # import 失败时返回原始字符串
        assert result == "openai:gpt-4o"

    def test_build_model_with_openai(self):
        """openai provider 返回 OpenAIChat 实例（若依赖可用）。"""
        _build_model = self._get_build_model()

        mock_openai_chat = MagicMock()
        mock_openai_module = MagicMock()
        mock_openai_module.OpenAIChat = mock_openai_chat

        with patch.dict("sys.modules", {"agno.models.openai": mock_openai_module}):
            result = _build_model("openai:gpt-4o", "test-key")

        mock_openai_chat.assert_called_once_with(id="gpt-4o", api_key="test-key")
        assert result == mock_openai_chat.return_value

    def test_build_model_with_custom_openai_like(self, monkeypatch):
        """custom provider 使用 AGNO_LLM_BASE_URL 初始化 OpenAILike。"""
        monkeypatch.setenv("AGNO_LLM_BASE_URL", "https://llm.example.com/v1")
        monkeypatch.setenv("AGNO_LLM_REASONING_EFFORT", "none")
        if "config" in sys.modules:
            del sys.modules["config"]
        if "agent.builder" in sys.modules:
            del sys.modules["agent.builder"]
        _build_model = self._get_build_model()

        mock_openai_like = MagicMock()
        mock_openai_module = MagicMock()
        mock_openai_module.OpenAILike = mock_openai_like

        with patch.dict("sys.modules", {"agno.models.openai": mock_openai_module}):
            result = _build_model("custom:qwen3-coder", "custom-key")

        mock_openai_like.assert_called_once_with(
            id="qwen3-coder",
            api_key="custom-key",
            base_url="https://llm.example.com/v1",
            provider="Fireworks",
            reasoning_effort="none",
        )
        assert result == mock_openai_like.return_value

    def test_build_model_custom_without_base_url(self, monkeypatch):
        """custom provider 缺少 AGNO_LLM_BASE_URL 时返回原始字符串。"""
        monkeypatch.delenv("AGNO_LLM_BASE_URL", raising=False)
        if "config" in sys.modules:
            del sys.modules["config"]
        if "agent.builder" in sys.modules:
            del sys.modules["agent.builder"]
        _build_model = self._get_build_model()

        result = _build_model("custom:qwen3-coder", "custom-key")
        assert result == "custom:qwen3-coder"

    def test_build_model_anthropic(self):
        """anthropic provider 返回 Claude 实例（若依赖可用）。"""
        _build_model = self._get_build_model()

        mock_claude = MagicMock()
        mock_anthropic_module = MagicMock()
        mock_anthropic_module.Claude = mock_claude

        mock_httpx = MagicMock()
        mock_async_client = MagicMock()
        mock_httpx.AsyncClient.return_value = mock_async_client
        mock_httpx.Timeout = MagicMock(return_value="timeout")
        mock_httpx.Limits = MagicMock(return_value="limits")

        with patch.dict("sys.modules", {
            "agno.models.anthropic": mock_anthropic_module,
            "httpx": mock_httpx,
        }):
            result = _build_model("anthropic:claude-3-5-sonnet-20241022", "ant-key")

        mock_claude.assert_called_once()
        call_kwargs = mock_claude.call_args[1]
        assert call_kwargs["id"] == "claude-3-5-sonnet-20241022"
        assert call_kwargs["api_key"] == "ant-key"

    def test_build_model_all_known_providers(self):
        """遍历所有已知 provider，验证 import 成功时返回 mock 实例而非字符串。"""
        _build_model = self._get_build_model()

        providers = [
            ("google",     "agno.models.google",     "Gemini"),
            ("groq",       "agno.models.groq",       "Groq"),
            ("deepseek",   "agno.models.deepseek",   "DeepSeek"),
            ("openrouter", "agno.models.openrouter",  "OpenRouter"),
            ("dashscope",  "agno.models.dashscope",  "DashScope"),
            ("mistral",    "agno.models.mistral",     "MistralChat"),
        ]

        for provider_name, module_path, class_name in providers:
            mock_cls = MagicMock(name=class_name)
            mock_module = MagicMock()
            setattr(mock_module, class_name, mock_cls)

            with patch.dict("sys.modules", {module_path: mock_module}):
                result = _build_model(f"{provider_name}:some-model", "key")

            # 不应该返回原始字符串
            assert result != f"{provider_name}:some-model", \
                f"provider={provider_name} 应返回实例，但返回了原始字符串"

    def test_build_model_ollama_no_api_key(self):
        """ollama provider 不传 api_key（本地服务不需要）。"""
        _build_model = self._get_build_model()

        mock_ollama = MagicMock()
        mock_module = MagicMock()
        mock_module.Ollama = mock_ollama

        with patch.dict("sys.modules", {"agno.models.ollama": mock_module}):
            result = _build_model("ollama:llama3", "ignored-key")

        # ollama 只传 id，不传 api_key
        mock_ollama.assert_called_once_with(id="llama3")


# ── get_agent 测试 ─────────────────────────────────────────────────────────────

class TestGetAgent:
    """测试 get_agent 全局单例行为。"""

    def test_get_agent_before_init(self, monkeypatch):
        """未 init 时调用 get_agent() 抛出 RuntimeError。"""
        import agent.builder as builder_mod

        # 强制把 _agent 置 None
        monkeypatch.setattr(builder_mod, "_agent", None)

        with pytest.raises(RuntimeError, match="尚未初始化"):
            builder_mod.get_agent()


class TestInitAgent:
    """测试 init_agent 的关键构造参数。"""

    @pytest.mark.asyncio
    async def test_init_agent_uses_history_runs(self, monkeypatch):
        import agent.builder as builder_mod
        from startup.fetch_config import AgentRuntimeConfig

        runtime_config = AgentRuntimeConfig(
            role="role",
            instructions=["do it"],
            additional_context="ctx",
        )

        mock_agent = MagicMock()
        mock_agent.id = "agent-test"
        mock_agent.name = "TestAgent"

        monkeypatch.setattr(builder_mod, "NUM_HISTORY_RUNS", 7)

        with patch.object(builder_mod, "build_tool_instances", return_value=[]), \
             patch.object(builder_mod, "_build_skills", return_value=None), \
             patch.object(builder_mod, "get_db", return_value=MagicMock()), \
             patch.object(builder_mod, "_build_model", return_value=MagicMock()), \
             patch.object(builder_mod, "Agent", return_value=mock_agent) as mock_agent_ctor:

            result = await builder_mod.init_agent(runtime_config)

        assert result is mock_agent
        kwargs = mock_agent_ctor.call_args.kwargs
        assert kwargs["num_history_runs"] == 7
        assert "num_history_messages" not in kwargs
        assert kwargs["read_chat_history"] is True
        assert kwargs["read_tool_call_history"] is True


class TestManagedMcpTools:
    """测试由应用统一托管 MCP 工具连接生命周期。"""

    @pytest.mark.asyncio
    async def test_connect_managed_mcp_tools_connects_only_mcp(self, monkeypatch):
        import agent.builder as builder_mod

        class TestTool(builder_mod.MCPTools):
            def __init__(self):
                super().__init__(command="python test_mcp.py")
                self.connect = AsyncMock(side_effect=self._mark_connected)

            async def _mark_connected(self):
                self._initialized = True
                return True

        mcp_tool = TestTool()
        # 同名但不继承 SDK 类型的工具不能被 Runtime 接管。
        regular_tool = type("MCPTools", (), {"initialized": True})()
        agent = MagicMock(tools=[mcp_tool, regular_tool])
        monkeypatch.setattr(builder_mod, "_managed_mcp_tools", [])

        await builder_mod.connect_managed_mcp_tools(agent)

        mcp_tool.connect.assert_awaited_once_with()
        assert builder_mod._managed_mcp_tools == [mcp_tool]

        # Agno 仅接管未初始化的 MCPTools；预连接后其 run 清理列表应保持为空。
        from agno.agent._init import connect_mcp_tools, disconnect_mcp_tools

        agent._mcp_tools_initialized_on_run = []
        await connect_mcp_tools(agent)
        await disconnect_mcp_tools(agent)

        assert agent._mcp_tools_initialized_on_run == []
        mcp_tool.connect.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_connect_managed_mcp_tools_fails_when_not_initialized(self, monkeypatch):
        import agent.builder as builder_mod

        class TestTool(builder_mod.MCPTools):
            initialized = False
            connect = AsyncMock()

        monkeypatch.setattr(builder_mod, "_managed_mcp_tools", [])

        with pytest.raises(RuntimeError, match="连接失败"):
            await builder_mod.connect_managed_mcp_tools(MagicMock(tools=[TestTool()]))

    @pytest.mark.asyncio
    async def test_connect_managed_mcp_tools_rolls_back_partial_connections(self, monkeypatch):
        """后续 MCP 连接失败时回收本轮已成功连接的工具。"""
        import agent.builder as builder_mod

        class TestTool(builder_mod.MCPTools):
            def __init__(self, initialized_after_connect):
                super().__init__(command="python test_mcp.py")
                self.initialized_after_connect = initialized_after_connect
                self.close = AsyncMock()

            async def connect(self):
                self._initialized = self.initialized_after_connect
                return self.initialized

        connected = TestTool(True)
        failed = TestTool(False)
        monkeypatch.setattr(builder_mod, "_managed_mcp_tools", [])

        with pytest.raises(RuntimeError, match="连接失败"):
            await builder_mod.connect_managed_mcp_tools(MagicMock(tools=[connected, failed]))

        connected.close.assert_awaited_once_with()
        assert builder_mod._managed_mcp_tools == []

    @pytest.mark.asyncio
    async def test_close_managed_mcp_tools_closes_in_reverse_order(self, monkeypatch):
        import agent.builder as builder_mod

        close_order = []

        class MCPTools:
            def __init__(self, name):
                self.name = name

            async def close(self):
                close_order.append(self.name)

        first = MCPTools("first")
        second = MCPTools("second")
        monkeypatch.setattr(builder_mod, "_managed_mcp_tools", [first, second])

        await builder_mod.close_managed_mcp_tools()

        assert close_order == ["second", "first"]
        assert builder_mod._managed_mcp_tools == []

# ── ensure_database 测试 ──────────────────────────────────────────────────────

class TestEnsureDatabase:
    """测试 ensure_database 创建/复用数据库逻辑（mock sqlalchemy）。"""

    def _get_ensure_database(self):
        if "agent.builder" in sys.modules:
            return sys.modules["agent.builder"].ensure_database
        return importlib.import_module("agent.builder").ensure_database

    def test_ensure_database_creates_when_not_exists(self):
        """目标 DB 不存在时执行 CREATE DATABASE。"""
        ensure_database = self._get_ensure_database()

        mock_engine  = MagicMock()
        mock_conn    = MagicMock()
        mock_result  = MagicMock()
        mock_result.scalar.return_value = None  # DB 不存在

        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__  = MagicMock(return_value=False)
        mock_conn.execute.return_value = mock_result

        mock_engine.connect.return_value = mock_conn

        # create_engine / make_url 是在函数内部 lazy import 的，需要 patch sqlalchemy 模块
        with patch("sqlalchemy.create_engine", return_value=mock_engine), \
             patch("sqlalchemy.engine.make_url") as mock_mu:
            mock_url = MagicMock()
            mock_url.database = "test-db"
            mock_url.set.return_value = mock_url
            mock_mu.return_value = mock_url

            ensure_database("postgresql://test:test@localhost:5432/test-db")

        # 验证 CREATE DATABASE 被调用（第二次 execute 是 CREATE，检查 call 数量）
        # execute 应被调用两次：第一次 SELECT 检查，第二次 CREATE DATABASE
        assert mock_conn.execute.call_count == 2

    def test_ensure_database_skips_when_exists(self):
        """目标 DB 已存在时不执行 CREATE DATABASE。"""
        ensure_database = self._get_ensure_database()

        mock_engine  = MagicMock()
        mock_conn    = MagicMock()
        mock_result  = MagicMock()
        mock_result.scalar.return_value = 1  # DB 已存在

        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__  = MagicMock(return_value=False)
        mock_conn.execute.return_value = mock_result

        mock_engine.connect.return_value = mock_conn

        with patch("sqlalchemy.create_engine", return_value=mock_engine), \
             patch("sqlalchemy.engine.make_url") as mock_mu:
            mock_url = MagicMock()
            mock_url.database = "test-db"
            mock_url.set.return_value = mock_url
            mock_mu.return_value = mock_url

            ensure_database("postgresql://test:test@localhost:5432/test-db")

        # 验证只调用了一次 execute（SELECT 检查），没有 CREATE
        assert mock_conn.execute.call_count == 1
