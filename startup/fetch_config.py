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

import asyncio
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

    # functions 列表：非空时限制只启用指定的 function，空时加载全部
    fn_names = [f.name for f in entry.functions] if entry.functions else None
    include_kwargs: dict[str, Any] = {"include_tools": fn_names} if fn_names else {}

    # 检测 cls 有哪些 enable_* 参数（默认 False 的开关型参数）
    sig = inspect.signature(cls.__init__)
    all_enable_params = {k for k in sig.parameters if k.startswith("enable_")}

    # 方案 A：按 fn_names 推断需要开启哪些 enable_*
    # enable_xxx → function 名为 xxx（去掉 enable_ 前缀）
    def _build_enable_kwargs(target_fns: list[str] | None) -> dict[str, Any]:
        if not all_enable_params:
            return {}
        if not target_fns:
            # 不限定 function，全量开启
            return {k: True for k in all_enable_params}
        fn_set = set(target_fns)
        # 必须显式传所有 enable_* 参数（包括 False），
        # 否则默认值为 True 的参数（如 CodingTools 的 enable_read_file 等）会被偷偷启用
        return {k: (k[len("enable_"):] in fn_set) for k in all_enable_params}

    # 构造参数：前台配置优先；未配置的 enable_* 再由已选 functions 推断补齐。
    extra_kwargs: dict[str, Any] = {}
    if support.constructor_param_values:
        extra_kwargs.update(support.constructor_param_values)

        # CodingTools 特殊处理：允许在默认白名单基础上追加命令
        if support.class_name == "CodingTools" and "allowed_commands" in extra_kwargs:
            configured_cmds = extra_kwargs["allowed_commands"]
            if isinstance(configured_cmds, list) and configured_cmds:
                default_cmds = list(getattr(cls, "DEFAULT_ALLOWED_COMMANDS", []))
                extra_kwargs["allowed_commands"] = list(set(default_cmds) | set(configured_cmds))
            else:
                extra_kwargs["allowed_commands"] = configured_cmds
    # 所有的工具都加入到system prompt的说明指令里
    extra_kwargs["add_instructions"] = True

    def _try_instantiate(enable_kwargs: dict[str, Any]) -> Any:
        effective_kwargs = {
            **enable_kwargs,
            **include_kwargs,
            **extra_kwargs,
        }
        return cls(**effective_kwargs)

    try:
        # 方案 A：只开启 fn_names 对应的 enable_*
        instance = _try_instantiate(_build_enable_kwargs(fn_names))
    except Exception as e:
        if "not present in the toolkit" in str(e) and all_enable_params:
            # fallback 方案 B：全量开启所有 enable_*，且不传 include_tools
            #
            # 为什么不过滤：
            #   方案 A 失败的根本原因是 「enable_xxx 去掉前缀后的名字」 与 toolkit 实际注册的 function 名不一致
            #   （如 enable_search 对应注册名为 web_search）。这种情况下 include_tools
            #   里的上报名也同样对不上实际注册名，强行过滤会再次报错。
            #   目前暂时全量加载作为安全兼容层，后续可考虑基于模糊匹配或进一步映射表来实现精确过滤。
            logger.debug(
                f"{support.class_name}: 方案A失败（{e}），fallback 到全量 enable_* + include_tools 再试"
            )
            try:
                # fallback 方案 B：全量开启所有 enable_*，但保留 include_tools 过滤
                # enable_xxx 短名与实际注册 function 名不一致时方案 A 必然失败，
                # 全量开启后让 toolkit 自身的 include_tools 机制做二次过滤
                instance = _try_instantiate({k: True for k in all_enable_params})
            except Exception as e2:
                logger.warning(f"加载 toolkit {support.class_name} 失败：{e2}")
                return None
        else:
            logger.warning(f"加载 toolkit {support.class_name} 失败：{e}")
            return None

    logger.info(f"已加载 agno toolkit: {support.class_name} (module={support.module}, functions={fn_names or 'all'})")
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
                        if key.lower() in ("x-source-contexts", "x-source-context", "x-source-user-id", "x-source-message-id"):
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


async def _probe_mcp_server(
    support: McpSupport,
    preset_env_vars: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> bool:
    """
    探测 MCP server 是否可用。

    - stdio：本地子进程，无需探测，直接放行
    - streamable-http / sse：用 httpx 发 MCP initialize 请求探测，并带上认证 header
      - 200 → server 正常响应，可用
      - 其他状态码（401/4xx/5xx）→ 认证失败或 server 异常，跳过
      - 连接异常 → server 不可达，跳过
    """
    transport = support.transport.lower()

    # stdio：本地子进程，__aenter__ 时才 spawn，不存在网络连接问题，直接放行
    if transport == "stdio":
        return True

    # streamable-http / sse：需要网络连通且认证通过才能用
    if not support.url:
        logger.warning("MCP url 为空，跳过")
        return False

    import httpx
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "probe", "version": "0.0.1"},
        },
    }
    # 探测请求带上认证 header（与 MCPTools 实例保持一致）
    env = _resolve_mcp_env(support, preset_env_vars)
    probe_headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **_env_to_headers(env),
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as hc:
            resp = await hc.post(
                support.url,
                json=payload,
                headers=probe_headers,
            )
        if resp.status_code == 200:
            logger.info(f"MCP server 可用: {support.url}")
            return True
        logger.warning(f"MCP server 返回 {resp.status_code}，跳过: {support.url}")
        return False
    except Exception as e:
        logger.warning(f"MCP server 不可达，跳过: {support.url} ({e})")
        return False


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
        拉取成功返回配置对象，失败返回 None（调用方应使用兜底配置）。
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
        if "RUNTIME_MISMATCH" in str(e):
            raise RuntimeMismatchError(
                "致命错误：Sabio 返回 RUNTIME_MISMATCH，当前 agent runtime 与服务端配置不一致，启动终止"
            ) from e
        logger.warning(f"拉取运行时配置失败（将使用兜底配置）：{e}")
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
    MCP 工具会预先做连通性验证，连接失败的工具不加入列表（避免运行时占用连接导致 arun 防塞）。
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
            # 启动时探测 MCP server 可用性（httpx 层，不走 anyio）
            # 探测不通则跳过，避免 agno 在 arun() 内部触发 anyio cancel scope 污染 event loop
            assert isinstance(entry.support, McpSupport)
            if not await _probe_mcp_server(entry.support, config.preset_env_vars):
                continue
            instances.append(instance)
            fn_names = [f.name for f in entry.functions] if entry.functions else None
            logger.info(f"MCP toolkit 已加载: {entry.toolkit_name} (transport={entry.support.transport}, version={entry.support.version}, functions={fn_names or 'all'})")
        else:
            # TODO: 其他来源
            continue

    return instances
