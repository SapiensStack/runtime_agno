"""
startup/fetch_config.py — 启动时从 TeamChat 动态拉取 agno 运行时配置

调用接口：
  GET /api/agent/runtime-config
    ?runtime=agno&runtime_version=<agno.__version__>&image_name=<TC_IMAGE_NAME>&image_tag=<TC_IMAGE_TAG>

接口返回结构：
  {
    "role": "...",
    "instructions": ["..."],
    "additional_context": "...",
    "tools": [
      {
        "source":       "agno" | "mcp",
        "toolkit_id":   "...",
        "toolkit_name": "...",
        "functions":    [{ "name": "...", "description": "..." }],
        // agno 专属支持配置
        "support": {
          "image_name": "...", "image_tag": "...", "agno_version": "...",
          "module": "agno.tools.websearch", "class_name": "WebSearchTools"
        }
        // mcp 专属支持配置
        // "support": {
        //   "server_id": "...", "version": "1.0.0",
        //   "transport": "streamable-http", "url": "http://...",
        //   "command": "", "env_vars": []
        // }
      }
    ]
  }

用法：
  config = await fetch_runtime_config(http_client, agno_version, image_name, image_tag)
  tool_instances = build_tool_instances(config)
"""
from __future__ import annotations

import importlib
import inspect
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from agent.mcp_context import current_session_id as _current_session_id
from agent.mcp_context import current_source_header, current_sources
from agent.mcp_debug import log_mcp_headers, register_mcp_tool_debug_info

logger = logging.getLogger("agno-agent.fetch_config")


class RuntimeMismatchError(RuntimeError):
    """Sabio server rejected this agent because its runtime does not match DB config."""


# ── 数据结构 ──────────────────────────────────────────────

@dataclass
class ToolFunction:
    name:        str
    description: str


@dataclass
class AgnoSupport:
    """agno 来源的支持配置"""
    image_name:                 str
    image_tag:                  str
    agno_version:               str
    module:                     str  # agno 模块路径，如 agno.tools.websearch
    class_name:                 str  # Toolkit 类名，如 WebSearchTools
    constructor_param_values:   dict[str, Any] = field(default_factory=dict)  # 用户配置的构造参数值


@dataclass
class McpSupport:
    """MCP 来源的支持配置"""
    server_id: str
    version:   str
    transport: str   # stdio | sse | streamable-http
    url:       str
    command:   str
    env_vars:  list[dict] = field(default_factory=list)


@dataclass
class ToolkitEntry:
    """统一的 toolkit 条目（agno 和 mcp 共用结构）"""
    source:       str          # "agno" | "mcp"
    toolkit_id:   str
    toolkit_name: str
    functions:    list[ToolFunction]
    support:      AgnoSupport | McpSupport


@dataclass
class SkillEntry:
    """技能条目"""
    id:          str
    name:        str
    description: str
    path:        str   # 技能目录绝对路径（共享存储挂载点内）
    version:     str = ""


@dataclass
class AgentRuntimeConfig:
    """拉取到的完整运行时配置"""
    role:               str
    instructions:       list[str]
    additional_context: str
    toolkits:           list[ToolkitEntry] = field(default_factory=list)
    skills:             list[SkillEntry]   = field(default_factory=list)
    preset_env_vars:    dict[str, str]     = field(default_factory=dict)
    lang:               str                = 'en'  # 语言偏好：en / zh


# ── 工具加载 ──────────────────────────────────────────────

def _instantiate_toolkit(cls: type, kwargs: dict[str, Any]) -> Any:
    """Agno 3.3.7 在注册前整批拒绝失效名单，只有能精确缩小名单时才重试一次。"""
    names = kwargs.get("include_tools")
    allowed = set(names or [])
    excluded = set(kwargs.get("exclude_tools") or [])
    try:
        instance = cls(**kwargs)
    except ValueError as exc:
        prefix = "Included tool(s) not present in the toolkit: "
        if not names or not str(exc).startswith(prefix):
            raise
        missing = set(str(exc).removeprefix(prefix).split(", "))
        if not missing < allowed:
            raise
        logger.warning("%s 跳过当前不可用的函数 %s", cls.__name__, sorted(missing))
        allowed -= missing
        instance = cls(**{**kwargs, "include_tools": [n for n in names if n in allowed]})

    if allowed or excluded:
        # 异步注册表包含同步函数和异步实现，不能只检查 instance.functions。
        registered = set(instance.get_async_functions())
        if allowed and (not registered or not registered.issubset(allowed)):
            raise ValueError("实际注册函数为空或超出授权范围")
        if registered & excluded:
            raise ValueError("实际注册函数中包含显式排除项")
    return instance


def _load_agno_toolkit(entry: ToolkitEntry) -> Any | None:
    """
    按 module + class_name 反射加载 agno Toolkit 实例。

    report_tools.py 上报时：
      - agentToolkits.name = Toolkit 子类的类名（如 WebSearchTools）
      - support.module = 完整模块路径（如 agno.tools.websearch）

    直接 importlib.import_module(module) + getattr(mod, class_name) 即可。
    构造参数优先使用 support.constructor_param_values（用户前台配置），
    未配置的值使用默认值（即不传，让 Toolkit 自身处理）。
    """
    assert isinstance(entry.support, AgnoSupport)
    support = entry.support

    try:
        mod = importlib.import_module(support.module)
        cls = getattr(mod, support.class_name)
    except ImportError as e:
        logger.warning(f"加载 toolkit {support.class_name} 失败（缺失依赖）：{e}")
        return None
    except Exception as e:
        logger.warning(f"加载 toolkit {support.class_name} 失败：{e}")
        return None

    try:
        kwargs = dict(support.constructor_param_values)
        params = inspect.signature(cls.__init__).parameters
        selected = list(dict.fromkeys(f.name for f in entry.functions))
        # 原始空选择沿用 SDK 默认值。构造参数中的名单只能进一步收窄授权。
        configured = kwargs.pop("include_tools", None)
        if configured is not None:
            if not isinstance(configured, list):
                raise ValueError("include_tools 必须是列表")
            selected = [n for n in selected if n in configured] if selected else list(configured)
            if not selected:
                raise ValueError("include_tools 与授权范围无交集")

        # SDK 使用 all or enable_x，冲突时撤销 all，保留显式开关和逐项选择。
        if kwargs.get("all") and any(k.startswith("enable_") and v is False for k, v in kwargs.items()):
            logger.warning("%s 存在显式禁用项，忽略 all=True", support.class_name)
            kwargs["all"] = False

        if selected:
            switches = {k.removeprefix("enable_"): k for k in params if k.startswith("enable_")}
            if cls.__module__ == "agno.tools.sofya":
                switches["extract_url_content"] = "enable_extract"
                switches["search_web"] = "enable_search"

            allowed = []
            for name in selected:
                switch = switches.get(name)
                if switch and kwargs.get(switch) is False:
                    logger.warning("%s 跳过已禁用的函数 %s", support.class_name, name)
                    continue
                # 构造参数里的 include_tools 只做过滤，不能单独开启默认禁用的函数。
                if switch and entry.functions:
                    kwargs.setdefault(switch, True)
                allowed.append(name)
            if not allowed:
                raise ValueError("所选函数均不可用")
            kwargs["include_tools"] = allowed

        if support.class_name == "CodingTools":
            commands = kwargs.get("allowed_commands")
            if isinstance(commands, list) and commands:
                defaults = getattr(cls, "DEFAULT_ALLOWED_COMMANDS", [])
                kwargs["allowed_commands"] = list(dict.fromkeys([*defaults, *commands]))

        # Workspace 等构造器不接受 add_instructions，避免向所有子类强塞参数。
        if "add_instructions" in params:
            kwargs.setdefault("add_instructions", True)
        instance = _instantiate_toolkit(cls, kwargs)
        if "add_instructions" not in kwargs and hasattr(instance, "add_instructions"):
            instance.add_instructions = True
    except Exception as e:
        logger.warning(f"加载 toolkit {support.class_name} 失败：{e}")
        return None

    logger.info("已加载 agno toolkit: %s (module=%s)", support.class_name, support.module)
    return instance


def _build_mcp_tool(entry: ToolkitEntry, preset_env_vars: dict[str, str] | None = None) -> Any | None:
    """
    将 MCP Server 配置转换为 agno MCPTools 实例。

    agno 的 MCPTools 支持两种模式：
      - stdio: MCPTools(command="npx", args=[...])
      - sse/streamable-http: MCPTools(url="http://...")

    env_vars 中 secret=True 的条目建议从环境变量取实际值，
    此处直接使用存储值（server 侧已处理加密或明文存储）。
    """
    assert isinstance(entry.support, McpSupport)
    support = entry.support

    try:
        from agent.source_mcp import SourceMCPTools as MCPTools

        # 解析 env_vars，替换系统占位符
        env = _resolve_mcp_env(support, preset_env_vars)

        transport = support.transport.lower()

        # functions 列表：非空时限制只启用指定的 function
        fn_names = [f.name for f in entry.functions] if entry.functions else None
        include_kwargs: dict[str, Any] = {"include_tools": fn_names} if fn_names else {}

        if transport == "stdio":
            if not support.command.strip():
                logger.warning(f"MCP toolkit {entry.toolkit_name}: command 为空，跳过")
                return None
            # stdio 模式： env_vars 全部作为子进程环境变量传入
            instance = MCPTools(
                command=support.command.strip(),
                transport="stdio",
                env=env if env else None,
                **include_kwargs,
            )
        elif transport in ("sse", "streamable-http"):
            if not support.url:
                logger.warning(f"MCP toolkit {entry.toolkit_name}: url 为空，跳过")
                return None
            # streamable-http / sse 模式： env_vars 转换为 HTTP header
            #   - key 为 "authorization"（大小写不敏感）→ 保留 Basic/Bearer 前缀，裸 token 补 Bearer
            #   - 其他 key（如 x-api-token）→ 直接作为同名 header 传入
            headers = _env_to_headers(env)
            # header_provider 每次工具调用时动态执行（agno 框架保证），
            # 从 _current_session_id ContextVar 读取当前会话 ID 并注入 x-source-session-id header，
            # 每个 session worker 是独立的 asyncio Task，ContextVar 天然隔离，无竞态问题。
            def _make_header_provider(static_headers: dict, toolkit_name: str, transport_name: str, endpoint_url: str) -> Any:
                def _provider() -> dict:
                    result = dict(static_headers)
                    for key in tuple(result):
                        if key.lower() in ("x-source-contexts", "x-source-context", "x-source-user-id", "x-source-message-id", "x-source-session-id"):
                            del result[key]
                    if current_source_header.get():
                        result["x-source-contexts"] = current_source_header.get()
                    sources = current_sources.get() or {}
                    if len(sources) == 1:
                        user_id, message_id = next(iter(sources.items()))
                        result["x-source-user-id"] = user_id
                        result["x-source-message-id"] = message_id
                    src = _current_session_id.get()
                    if src:
                        result["x-source-session-id"] = src
                    log_mcp_headers(
                        toolkit_name=toolkit_name,
                        transport=transport_name,
                        url=endpoint_url,
                        headers=result,
                    )
                    return result
                return _provider
            instance = MCPTools(
                url=support.url,
                transport=transport,
                header_provider=_make_header_provider(headers, entry.toolkit_name, support.transport, support.url),
                refresh_connection=False,
                **include_kwargs,
            )
            register_mcp_tool_debug_info(
                tool_names=fn_names or [],
                toolkit_name=entry.toolkit_name,
                transport=support.transport,
                url=support.url,
                server_id=support.server_id,
            )
        else:
            logger.warning(f"MCP toolkit {entry.toolkit_name}: 未知 transport={support.transport}，跳过")
            return None

        return instance

    except ImportError as e:
        logger.warning(f"加载 MCPTools 失败（缺失依赖）：{e}")
        return None
    except Exception as e:
        logger.warning(f"配置 MCP toolkit {entry.toolkit_name} 失败：{e}")
        return None


def _resolve_mcp_env(support: McpSupport, preset_env_vars: dict[str, str] | None = None) -> dict[str, str]:
    """
    解析 McpSupport.env_vars，返回 k/v 字典。

    每个 env_var 条目的取值优先级：
      1. dynamic 字段非空：从系统环境变量映射表中查找对应值
      2. dynamic 为空：直接使用 value 字段的静态值
      agent 客户端不支持的动态变量（如 ADMIN_TOKEN）跳过。
    """
    import os as _os
    # 系统动态变量映射表
    _dynamic_map: dict[str, str] = {
        **(preset_env_vars or {}),
        "AGENT_ID":    _os.environ.get("AGNO_TEAMCHAT_AGENT_ID", ""),
        "AGENT_NAME":  _os.environ.get("AGNO_TEAMCHAT_AGENT_NAME", ""),
        "AGENT_TOKEN": _os.environ.get("AGNO_TEAMCHAT_TOKEN", ""),
    }
    # agent 客户端无法获取的动态变量，跳过
    _skip_dynamics = {"ADMIN_TOKEN"}

    result: dict[str, str] = {}
    for ev in (support.env_vars or []):
        key     = ev.get("key", "")
        value   = ev.get("value", "") or ""
        dynamic = ev.get("dynamic", "") or ""
        if not key:
            continue
        if dynamic:
            if dynamic in _skip_dynamics:
                logger.debug(f"MCP env_var '{key}' 使用不支持的动态变量 '{dynamic}'，跳过")
                continue
            resolved = _dynamic_map.get(dynamic, "")
            if not resolved:
                logger.debug(f"MCP env_var '{key}' 动态变量 '{dynamic}' 未设置，跳过")
                continue
            result[key] = resolved
        else:
            # 静态值直接使用
            if value:
                result[key] = value
    return result


def _env_to_headers(env: dict[str, str]) -> dict[str, str]:
    """转换 HTTP header：保留 Basic/Bearer，裸 token 补 Bearer，其他直接传入。空值跳过。"""
    headers: dict[str, str] = {}
    for key, val in env.items():
        value = val.strip()
        if not value:
            logger.debug(f"MCP header '{key}' 值为空，跳过")
            continue
        if key.lower() == "authorization":
            headers["Authorization"] = value if value.lower().startswith(("bearer ", "basic ")) else f"Bearer {value}"
        else:
            headers[key] = value
    return headers


# ── 主入口 ──────────────────────────────────────────────────

async def fetch_runtime_config(
    http_client: Any,
    agno_version: str,
    image_name:   str = "",
    image_tag:    str = "",
) -> Optional[AgentRuntimeConfig]:
    """
    从 TeamChat server 拉取 agno 运行时配置。

    Parameters
    ----------
    http_client : sabio_client_sdk.rest.HttpClient
        已通过 set_api_token() 配置好认证的 HTTP 客户端实例。
    agno_version : str
        当前 agno 版本号（agno.__version__）。
    image_name : str
        镜像名（TC_IMAGE_NAME），用于过滤 agno 工具；未设置时为空字符串。
    image_tag : str
        镜像 tag（TC_IMAGE_TAG），用于过滤 agno 工具；未设置时为空字符串。

    Returns
    -------
    AgentRuntimeConfig | None
        拉取成功返回配置对象，失败返回 None（调用方终止启动）。
    """
    params: list[str] = [f"runtime=agno", f"runtime_version={agno_version}"]
    if image_name:
        params.append(f"image_name={image_name}")
    if image_tag:
        params.append(f"image_tag={image_tag}")
    query = "&".join(params)

    try:
        data = await http_client.get(f"/api/agent/runtime-config?{query}")
    except Exception as e:
        if "RUNTIME_MISMATCH" in str(e) or "RUNTIME_VERSION_MISMATCH" in str(e):
            raise RuntimeMismatchError(
                "Sabio 运行时类型或版本不匹配，启动终止"
            ) from e
        logger.warning(f"拉取运行时配置失败：{e}")
        return None

    role               = data.get("role") or ""
    instructions       = data.get("instructions") or []
    additional_context = data.get("additional_context") or ""

    # 解析统一 tools 数组
    toolkits: list[ToolkitEntry] = []
    for t in data.get("tools") or []:
        source       = t.get("source", "")
        toolkit_id   = t.get("toolkit_id", "")
        toolkit_name = t.get("toolkit_name", "")
        functions    = [
            ToolFunction(name=f.get("name", ""), description=f.get("description", ""))
            for f in (t.get("functions") or [])
        ]
        raw_support = t.get("support") or {}

        if source == "agno":
            support: AgnoSupport | McpSupport = AgnoSupport(
                image_name=raw_support.get("image_name", ""),
                image_tag=raw_support.get("image_tag", ""),
                agno_version=raw_support.get("agno_version", ""),
                module=raw_support.get("module", ""),
                class_name=raw_support.get("class_name", ""),
                constructor_param_values=raw_support.get("constructor_param_values") or {},
            )
        elif source == "mcp":
            support = McpSupport(
                server_id=raw_support.get("server_id", ""),
                version=raw_support.get("version", ""),
                transport=raw_support.get("transport", ""),
                url=raw_support.get("url", ""),
                command=raw_support.get("command", ""),
                env_vars=raw_support.get("env_vars") or [],
            )
        else:
            # TODO: 其他来源（custom 等）
            logger.warning(f"未知 toolkit 来源 source={source!r}，跳过 {toolkit_name}")
            continue

        toolkits.append(ToolkitEntry(
            source=source,
            toolkit_id=toolkit_id,
            toolkit_name=toolkit_name,
            functions=functions,
            support=support,
        ))

    # 解析 skills 数组
    skills: list[SkillEntry] = []
    for s in data.get("skills") or []:
        skill_id   = s.get("id", "")
        name       = s.get("name", "")
        description = s.get("description", "")
        path       = s.get("path", "")
        if not path:
            logger.warning(f"skill {name!r} path 为空，跳过")
            continue
        skills.append(SkillEntry(id=skill_id, name=name, description=description, path=path))

    lang = data.get("lang") or "en"

    logger.info(
        f"运行时配置拉取成功："
        f"agno={sum(1 for t in toolkits if t.source == 'agno')} "
        f"mcp={sum(1 for t in toolkits if t.source == 'mcp')} "
        f"skills={len(skills)} "
        f"lang={lang}"
    )
    return AgentRuntimeConfig(
        role=role,
        instructions=instructions,
        additional_context=additional_context,
        toolkits=toolkits,
        skills=skills,
        preset_env_vars=data.get("preset_env_vars") or {},
        lang=lang,
    )


async def build_tool_instances(config: AgentRuntimeConfig) -> list[Any]:
    """
    将 AgentRuntimeConfig.toolkits 转换为 agno Toolkit 实例列表。

    agno 来源优先，mcp 来源次之。加载失败的工具跳过（不影响主流程）。
    MCP 由 connect_managed_mcp_tools 统一按真实传输握手，SSE 入口不接受 initialize POST。
    """
    instances: list[Any] = []

    for entry in config.toolkits:
        if entry.source == "agno":
            instance = _load_agno_toolkit(entry)
            if instance is not None:
                instances.append(instance)
        elif entry.source == "mcp":
            instance = _build_mcp_tool(entry, config.preset_env_vars)
            if instance is None:
                continue
            instances.append(instance)
            fn_names = [f.name for f in entry.functions] if entry.functions else None
            logger.info(f"MCP toolkit 已加载: {entry.toolkit_name} (transport={entry.support.transport}, version={entry.support.version}, functions={fn_names or 'all'})")
        else:
            # TODO: 其他来源
            continue

    return instances
