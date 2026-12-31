"""
test_fetch_config.py — runtime toolkit 加载逻辑测试
"""
from __future__ import annotations

import sys
import types
from unittest.mock import AsyncMock, MagicMock

import pytest

from startup.fetch_config import (
    AgnoSupport,
    McpSupport,
    ToolkitEntry,
    ToolFunction,
    _build_mcp_tool,
    _env_to_headers,
    _load_agno_toolkit,
    _resolve_mcp_env,
)


def test_resolve_mcp_env_uses_server_preset(monkeypatch):
    """服务端预设变量参与 dynamic 解析，本地 Agent 身份变量仍优先。"""
    monkeypatch.setenv("AGNO_TEAMCHAT_AGENT_ID", "local-agent")
    support = McpSupport(
        server_id="server-mcp",
        version="1",
        transport="streamable-http",
        url="https://mcp.example.com",
        command="",
        env_vars=[
            {"key": "Authorization", "dynamic": "PLANE.PAT"},
            {"key": "X-Agent", "dynamic": "AGENT_ID"},
        ],
    )

    assert _resolve_mcp_env(support, {"PLANE.PAT": "plane-token", "AGENT_ID": "server-agent"}) == {
        "Authorization": "plane-token",
        "X-Agent": "local-agent",
    }


def test_load_agno_toolkit_prefers_saved_enable_constructor_params(monkeypatch):
    """constructor_param_values 中的 enable_* 优先，缺失项由自动推断补齐。"""

    class CodingTools:
        DEFAULT_ALLOWED_COMMANDS = ["ls"]

        def __init__(
            self,
            enable_ls: bool = True,
            enable_run_shell_command: bool = True,
            allowed_commands: list[str] | None = None,
            add_instructions: bool = False,
            include_tools: list[str] | None = None,
        ):
            self.enable_ls = enable_ls
            self.enable_run_shell_command = enable_run_shell_command
            self.allowed_commands = allowed_commands
            self.add_instructions = add_instructions
            self.include_tools = include_tools

        def get_async_functions(self):
            return dict.fromkeys(self.include_tools)

    module = types.ModuleType("fake_agno_coding")
    module.CodingTools = CodingTools
    monkeypatch.setitem(sys.modules, "fake_agno_coding", module)

    entry = ToolkitEntry(
        source="agno",
        toolkit_id="tk-coding",
        toolkit_name="CodingTools",
        functions=[
            ToolFunction(name="ls", description=""),
            ToolFunction(name="run_shell_command", description=""),
        ],
        support=AgnoSupport(
            image_name="",
            image_tag="",
            agno_version="",
            module="fake_agno_coding",
            class_name="CodingTools",
            constructor_param_values={
                "enable_ls": False,
                "allowed_commands": ["pwd"],
            },
        ),
    )

    instance = _load_agno_toolkit(entry)

    assert instance is not None
    assert instance.enable_ls is False
    assert instance.enable_run_shell_command is True
    assert sorted(instance.allowed_commands) == ["ls", "pwd"]
    assert instance.add_instructions is True
    assert instance.include_tools == ["run_shell_command"]


def test_load_agno_toolkit_infers_enable_params_missing_from_saved_config(monkeypatch):
    """后台未配置的 enable_* 才使用 functions 推断值。"""

    class WebSearchTools:
        def __init__(
            self,
            enable_news: bool = True,
            enable_search: bool = True,
            add_instructions: bool = False,
            include_tools: list[str] | None = None,
        ):
            self.enable_news = enable_news
            self.enable_search = enable_search
            self.add_instructions = add_instructions
            self.include_tools = include_tools

        def get_async_functions(self):
            return dict.fromkeys(self.include_tools)

    module = types.ModuleType("fake_agno_websearch")
    module.WebSearchTools = WebSearchTools
    monkeypatch.setitem(sys.modules, "fake_agno_websearch", module)

    entry = ToolkitEntry(
        source="agno",
        toolkit_id="tk-web",
        toolkit_name="WebSearchTools",
        functions=[
            ToolFunction(name="news", description=""),
        ],
        support=AgnoSupport(
            image_name="",
            image_tag="",
            agno_version="",
            module="fake_agno_websearch",
            class_name="WebSearchTools",
            constructor_param_values={
                "enable_search": True,
            },
        ),
    )

    instance = _load_agno_toolkit(entry)

    assert instance is not None
    assert instance.enable_news is True
    assert instance.enable_search is True
    assert instance.add_instructions is True
    assert instance.include_tools == ["news"]


@pytest.mark.parametrize("scheme", ["Basic", "basic", "bAsIc", "Bearer", "bearer", "bEaReR"])
@pytest.mark.parametrize("header_name", ["Authorization", "authorization", "AUTHORIZATION"])
def test_env_to_headers_preserves_authorization_scheme(scheme, header_name):
    value = f"{scheme} Y2xpZW50OnNlY3JldA=="
    assert _env_to_headers({header_name: f"  {value}  "}) == {"Authorization": value}


def test_env_to_headers_does_not_duplicate_bearer_prefix():
    """Authorization value 已含 Bearer 时不重复添加前缀。"""
    assert _env_to_headers({"Authorization": "Bearer token"}) == {"Authorization": "Bearer token"}
    assert _env_to_headers({"authorization": "token"}) == {"Authorization": "Bearer token"}


def test_build_http_mcp_tool_uses_temporary_call_connections(monkeypatch):
    """HTTP MCP 使用临时调用连接，避免跨任务退出 AnyIO context。"""
    mock_mcp_tools = MagicMock()
    monkeypatch.setattr("agent.source_mcp.SourceMCPTools", mock_mcp_tools)

    entry = ToolkitEntry(
        source="mcp",
        toolkit_id="tk-mcp",
        toolkit_name="teamchat",
        functions=[ToolFunction(name="send_message", description="")],
        support=McpSupport(
            server_id="server-mcp",
            version="1",
            transport="streamable-http",
            url="https://mcp.example.com",
            command="",
            env_vars=[],
        ),
    )

    result = _build_mcp_tool(entry)

    assert result is mock_mcp_tools.return_value
    assert mock_mcp_tools.call_args.kwargs["refresh_connection"] is False


def test_build_stdio_mcp_tool_keeps_persistent_connection(monkeypatch):
    """stdio MCP 不启用仅适用于 HTTP 动态请求头的临时连接。"""
    mock_mcp_tools = MagicMock()
    monkeypatch.setattr("agent.source_mcp.SourceMCPTools", mock_mcp_tools)

    entry = ToolkitEntry(
        source="mcp",
        toolkit_id="tk-mcp",
        toolkit_name="local",
        functions=[],
        support=McpSupport(
            server_id="server-mcp",
            version="1",
            transport="stdio",
            url="",
            command="python server.py",
            env_vars=[],
        ),
    )

    _build_mcp_tool(entry)

    assert "refresh_connection" not in mock_mcp_tools.call_args.kwargs


async def test_v3_toolkit_discovery_and_explicit_permissions():
    from startup.report_tools import report_tools
    from startup.fetch_config import fetch_runtime_config
    from config import TC_IMAGE_NAME, TC_IMAGE_TAG

    http = AsyncMock()
    await report_tools(http)
    path, report = http.post.await_args.args
    assert path == "/api/agent-tools/report"
    assert report["agno_version"] == "3.3.7"
    assert (report["image_name"], report["image_tag"]) == (TC_IMAGE_NAME, TC_IMAGE_TAG)
    http.get.return_value = {"tools": []}
    await fetch_runtime_config(http, report["agno_version"], TC_IMAGE_NAME, TC_IMAGE_TAG)
    assert http.get.await_args.args[0] == (
        f"/api/agent/runtime-config?runtime=agno&runtime_version=3.3.7&image_name={TC_IMAGE_NAME}&image_tag={TC_IMAGE_TAG}"
    )
    modules = {tool["name"]: tool["module"] for tool in report["toolkits"]}
    for name in ("FileTools", "LocalFileSystemTools"):
        tool = next(t for t in report["toolkits"] if t["name"] == name)
        names = [fn["name"] for fn in tool["functions"]]
        assert "read_file" in names and "check_escape" not in names
        entry = ToolkitEntry("agno", "file", name, [ToolFunction(fn, "") for fn in names],
                             AgnoSupport("", "", "3.3.7", modules[name], name))
        assert set(_load_agno_toolkit(entry).functions) == set(names)
    assert modules["FileTools"] == "agno.tools.file.file"
    assert modules["KnowledgeManagementTools"] == "agno.tools.knowledge.management"
    entry = ToolkitEntry(
        source="agno", toolkit_id="coding", toolkit_name="CodingTools", functions=[],
        support=AgnoSupport("", "", "3.3.7", modules["CodingTools"], "CodingTools"),
    )
    assert "run_shell" not in _load_agno_toolkit(entry).functions
    entry.functions = [ToolFunction(name="read_file", description="")]
    assert set(_load_agno_toolkit(entry).functions) == {"read_file"}


async def test_runtime_version_mismatch_stops_startup():
    from startup.fetch_config import fetch_runtime_config, RuntimeMismatchError

    http = AsyncMock()
    http.get.side_effect = RuntimeError("RUNTIME_VERSION_MISMATCH")
    with pytest.raises(RuntimeMismatchError):
        await fetch_runtime_config(http, "3.3.7")


@pytest.mark.parametrize(("selected", "params", "expected"), [
    (["check_escape", "read_file", "delete_file"], {}, {"read_file", "delete_file"}),
    (["check_escape", "read_file", "delete_file"], {"enable_delete_file": False}, {"read_file"}),
    (["check_escape"], {}, set()),
    (["delete_file"], {"enable_delete_file": False}, set()),
    (["read_file"], {"enable_delete_file": True}, {"read_file"}),
    ([], {}, None),
])
def test_file_tools_permissions(selected, params, expected):
    from agno.tools.file import FileTools

    entry = ToolkitEntry(
        source="agno", toolkit_id="file", toolkit_name="FileTools",
        functions=[ToolFunction(name=name, description="") for name in selected],
        support=AgnoSupport("", "", "3.3.7", "agno.tools.file.file", "FileTools", params),
    )
    toolkit = _load_agno_toolkit(entry)
    if expected is None:
        assert set(toolkit.functions) == set(FileTools().functions)
    elif expected:
        assert set(toolkit.functions) == expected
    else:
        assert toolkit is None


def _coding_entry(names, **kwargs):
    return ToolkitEntry(
        "agno", "coding", "CodingTools", [ToolFunction(n, "") for n in names],
        AgnoSupport("", "", "3.3.7", "agno.tools.coding", "CodingTools", kwargs),
    )


@pytest.mark.parametrize(("names", "kwargs", "expected"), [
    ([], {"include_tools": ["run_shell"]}, set()),
    (["run_shell"], {"all": True, "enable_run_shell": False}, set()),
    (["run_shell", "read_file"], {"all": True, "enable_run_shell": False}, {"read_file"}),
    (["read_file", "old_fn", "older_fn"], {}, {"read_file"}),
    (["old_fn"], {}, set()),
    (["read_file"], {"include_tools": ["run_shell"]}, set()),
    (["read_file"], {"include_tools": []}, set()),
    (["read_file"], {"include_tools": ["run_shell", "read_file"]}, {"read_file"}),
    (["read_file", "edit_file"], {"exclude_tools": ["edit_file"]}, {"read_file"}),
])
def test_coding_registration_boundaries(names, kwargs, expected):
    instance = _load_agno_toolkit(_coding_entry(names, **kwargs))
    if expected:
        assert set(instance.get_async_functions()) == expected
    else:
        assert instance is None


def test_disabled_switch_overrides_all_without_selection():
    instance = _load_agno_toolkit(_coding_entry([], all=True, enable_run_shell=False))
    assert "run_shell" not in instance.get_async_functions()


def test_sofya_uses_registered_names():
    entry = ToolkitEntry(
        "agno", "sofya", "SofyaTools", [ToolFunction("extract_url_content", "")],
        AgnoSupport("", "", "3.3.7", "agno.tools.sofya", "SofyaTools"),
    )
    assert set(_load_agno_toolkit(entry).get_async_functions()) == {"extract_url_content"}
    entry.support.constructor_param_values = {"enable_extract": False, "all": True}
    assert _load_agno_toolkit(entry) is None


def test_rejects_extra_async_registration(monkeypatch):
    class Unfiltered:
        def __init__(self, include_tools):
            self.include_tools = include_tools

        def get_async_functions(self):
            return {"read_file": None, "run_shell": None}

    monkeypatch.setattr("agno.tools.coding.CodingTools", Unfiltered)
    assert _load_agno_toolkit(_coding_entry(["read_file"])) is None
