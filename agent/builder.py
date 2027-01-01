"""
agent/builder.py — Agent 生命周期管理

负责：
- _build_model：从 'provider:model_id' 字符串构建 agno Model 实例
- _build_skills：加载 LocalSkills，汇总 Skills 对象
- ensure_database：确保目标数据库存在，不存在则创建
- get_db：PostgresDb 单例
- init_agent：根据运行时配置创建 Agent 单例
- connect_managed_mcp_tools / close_managed_mcp_tools：托管 MCP 连接生命周期
- get_agent：返回 Agent 单例（未初始化则 raise）
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

from agno.agent import Agent
from agno.compaction import Compaction
from agno.db.postgres import PostgresDb
from agno.offload import ResultStore
from agno.skills import Skills
from agno.skills.loaders.local import LocalSkills
from agno.tools.mcp import MCPTools
from sqlalchemy.engine import URL

from agent import desktop
from config import (
    DESKTOP_ENABLED,
    AGENT_ID,
    AGENT_NAME,
    API_KEY,
    COMPACTION_AT_TOKENS,
    COMPACTION_ENABLED,
    DB_URL,
    DEBUG_MODE,
    MAX_TOOL_CALLS_FROM_HISTORY,
    MODEL,
    LLM_BASE_URL,
    LLM_REASONING_EFFORT,
    NUM_HISTORY_RUNS,
    OFFLOAD_THRESHOLD_CHARS,
    OFFLOAD_TOOL_RESULTS,
)
from startup.fetch_config import AgentRuntimeConfig, build_tool_instances

logger = logging.getLogger(__name__)


# ── Model builder ────────────────────────────────────────────────────────────

def _build_model(model_str: str, api_key: str) -> Any:
    """
    从 'provider:model_id' 字符串构建 agno Model 实例。
    如果格式不包含 ':'，直接返回字符串让 agno 自行解析。

    支持的 provider：
      anthropic  → Claude         (pip install anthropic)
      openai     → OpenAIChat      (pip install openai)
      google     → Gemini          (pip install google-genai)
      groq       → Groq            (pip install groq)
      deepseek   → DeepSeek        (pip install openai)
      ollama     → Ollama          (pip install ollama)
      openrouter → OpenRouter      (pip install openai)
      custom     → OpenAILike      (自建 OpenAI-compatible 服务，需 AGNO_LLM_BASE_URL)
      siliconflow→ SiliconFlow     (pip install openai)
      dashscope  → DashScope       (pip install dashscope)
      mistral    → MistralChat     (pip install mistral)
    """
    if ":" not in model_str:
        return model_str
    provider, model_id = model_str.split(":", 1)

    try:
        if provider == "anthropic":
            from agno.models.anthropic import Claude
            import httpx
            # 禁用 keep-alive 连接复用，避免复用过期连接导致 RemoteProtocolError
            # "peer closed connection without sending complete message body"
            # 是 httpx 复用了服务端已关闭的 keep-alive 连接的经典问题
            _http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(600.0, connect=10.0),
                limits=httpx.Limits(
                    max_keepalive_connections=0,  # 禁用 keep-alive 连接复用
                    max_connections=10,
                ),
            )
            return Claude(id=model_id, api_key=api_key or None, http_client=_http_client)

        elif provider == "openai":
            from agno.models.openai import OpenAIChat
            return OpenAIChat(id=model_id, api_key=api_key or None)

        elif provider == "opencode":
            from agno.models.openai import OpenAILike
            # !IMPORTANCE: OpenAIChat类内部会判断如果provider是["AIMLAPI", "Fireworks", "Nvidia", "VLLM"]这几个其中之一的话，工具参数会去除 "requires_confirmation", "external_execution", "approval_type" 这几个，避免模型供应商接口报错。因此这里provider暂时传 Fireworks
            return OpenAILike(id=model_id, api_key=api_key or None, base_url="https://opencode.ai/zen/go/v1", provider="Fireworks")

        elif provider == "custom":
            if not LLM_BASE_URL:
                logger.warning("_build_model: provider=custom 需要配置 AGNO_LLM_BASE_URL，返回原始字符串")
                return model_str
            from agno.models.openai import OpenAILike
            return OpenAILike(
                id=model_id,
                api_key=api_key or None,
                base_url=LLM_BASE_URL,
                provider="Fireworks",
                reasoning_effort=LLM_REASONING_EFFORT,
            )

        elif provider == "google":
            from agno.models.google import Gemini
            return Gemini(id=model_id, api_key=api_key or None)

        elif provider == "groq":
            from agno.models.groq import Groq
            return Groq(id=model_id, api_key=api_key or None)

        elif provider == "deepseek":
            from agno.models.deepseek import DeepSeek
            return DeepSeek(id=model_id, api_key=api_key or None)

        elif provider == "ollama":
            from agno.models.ollama import Ollama
            return Ollama(id=model_id)  # ollama 本地无需 api_key

        elif provider == "openrouter":
            from agno.models.openrouter import OpenRouter
            return OpenRouter(id=model_id, api_key=api_key or None)

        elif provider == "dashscope":
            from agno.models.dashscope import DashScope
            return DashScope(id=model_id, api_key=api_key or None)

        elif provider == "mistral":
            from agno.models.mistral import MistralChat
            return MistralChat(id=model_id, api_key=api_key or None)

        else:
            logger.warning(f"_build_model: 未知 provider '{provider}'，返回原始字符串")
            return model_str

    except ImportError as e:
        logger.warning(f"_build_model: 加载 {provider} 失败（{e}），返回原始字符串")
        return model_str


# ── Skills builder ───────────────────────────────────────────────────────────

def _build_skills(runtime_config: AgentRuntimeConfig) -> Optional[Skills]:
    """
    用 agno 原生 Skills 机制加载技能。

    每个 SkillEntry.path 指向一个 skill 目录（含 SKILL.md），
    用 LocalSkills 逐一加载，汇总成一个 Skills 实例挂到 agent.skills。

    加载机制说明：
    - agent 启动时只把 name + description 注入 system prompt（轻量元数据）
    - agent 需要使用某个 skill 时，主动调 get_skill_instructions(skill_name) 按需加载完整正文
    - 这样避免了把所有 skill 全文在每次 arun 时全部注入，节省 token
    """
    if not runtime_config.skills:
        return None

    loaders = []
    for skill in runtime_config.skills:
        if not os.path.isdir(skill.path):
            logger.warning(f"skill '{skill.name}' 目录不存在，跳过: {skill.path}")
            continue
        loaders.append(LocalSkills(path=skill.path))
        logger.info(f"已注册 skill loader: {skill.name} ({skill.path})")

    if not loaders:
        return None

    try:
        skills_obj = Skills(loaders=loaders)
        logger.info(f"Skills 加载完成，共 {len(skills_obj.get_all_skills())} 个 skill")
        return skills_obj
    except Exception as e:
        logger.warning(f"Skills 加载失败，跳过: {e}")
        return None


# ── DB 单例 ──────────────────────────────────────────────────────────────────

# 模块级单例：db 全局复用，避免重复创建连接池
_db: Optional[PostgresDb] = None


def ensure_database(db_url: str | URL) -> None:
    """确保目标数据库存在，不存在则创建。"""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    url = make_url(db_url)
    db_name = url.database

    admin_url = url.set(database="postgres")
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": db_name}
            ).scalar()
            if not exists:
                quoted = engine.dialect.identifier_preparer.quote_identifier(db_name)
                conn.execute(text(f"CREATE DATABASE {quoted}"))
                logger.info(f"数据库 {db_name} 创建成功")
            else:
                logger.info(f"数据库 {db_name} 已存在")
    finally:
        engine.dispose()


def get_db() -> PostgresDb:
    global _db
    if _db is None:
        _db = PostgresDb(db_url=DB_URL)
    return _db


# ── Agent 单例 ───────────────────────────────────────────────────────────────

# 模块级单例：agent 全局复用
_agent: Optional[Agent] = None
# agent 的基础 additional_context（不含 learning context），用于每次 arun 前动态拼接
_agent_base_additional_context: str = ""
# 由应用进程托管的 MCP 工具。启动时预连接可避免 Agno 将共享工具登记到
# 单次 run 的清理列表，进而防止并发 run 互相关闭 MCP 连接。
_managed_mcp_tools: list[Any] = []


async def connect_managed_mcp_tools(agent: Agent) -> None:
    """预连接 Agent 的 MCP 工具，并将其生命周期提升到应用进程级。"""
    global _managed_mcp_tools
    tools = agent.tools if isinstance(agent.tools, list) else []
    connected: list[Any] = []

    try:
        for tool in tools:
            if not isinstance(tool, MCPTools) or tool in _managed_mcp_tools:
                continue
            connected_ok = await tool.connect()
            if not connected_ok or not tool.initialized:
                raise RuntimeError(f"MCP 工具连接失败: {tool}")
            connected.append(tool)
            logger.info("MCP 工具已由应用托管连接: %s", tool)
    except BaseException:
        # 启动失败时只回收本轮已连接工具，避免遗留半初始化连接。
        for tool in reversed(connected):
            try:
                await tool.close()
            except BaseException as close_error:
                logger.warning("回收 MCP 工具连接失败: %s", close_error)
        raise

    _managed_mcp_tools.extend(connected)


async def close_managed_mcp_tools() -> None:
    """按连接逆序关闭由应用托管的 MCP 工具。"""
    global _managed_mcp_tools
    tools = _managed_mcp_tools
    _managed_mcp_tools = []

    for tool in reversed(tools):
        try:
            await tool.close()
            logger.info("应用托管的 MCP 工具已关闭: %s", tool)
        except BaseException as error:
            logger.warning("关闭应用托管的 MCP 工具失败: %s", error)


async def init_agent(runtime_config: AgentRuntimeConfig) -> Agent:
    """
    根据运行时配置创建 agent 单例，并写入模块级 _agent 变量。

    post_hooks 不在此处设置，由 process_message 在每次 run 前动态绑定。
    session 层通过全局 Agent run lock 保证该单例不会被不同 session 并发调用。
    """
    global _agent, _agent_base_additional_context
    role               = runtime_config.role
    instructions       = list(runtime_config.instructions)
    additional_context = runtime_config.additional_context
    additional_context += "\n\n历史记忆中的工具可能已不可用，请忽略记忆中的工具信息。"
    # 保存基础值，process_message 每次 arun 前会在此基础上动态追加 learning context
    _agent_base_additional_context = additional_context
    tools              = await build_tool_instances(runtime_config)

    if DESKTOP_ENABLED:
        tools.append(desktop.desktop_browser)
        tools.append(desktop.desktop_app)
        tools.append(desktop.desktop_gui)

    # 用 agno 原生 Skills 机制加载技能：
    # 启动时只把 name+description 注入 system prompt，完整 instructions 按需懒加载
    skills_obj = _build_skills(runtime_config)
    skill_count = len(skills_obj.get_all_skills()) if skills_obj else 0

    logger.info(f"使用动态配置创建 agent：tools={len(tools)} skills={skill_count}")

    # SDK 的 True 只处理模型超限，显式设置阈值才主动压缩。
    compaction = COMPACTION_ENABLED
    if COMPACTION_ENABLED and COMPACTION_AT_TOKENS is not None:
        compaction = Compaction(compact_at_tokens=COMPACTION_AT_TOKENS)

    _agent = Agent(
        name=AGENT_NAME,
        id=AGENT_ID,
        # user_id 不在构造函数里设置，在 arun() 调用时动态传入
        model=_build_model(MODEL, API_KEY),
        # SOUL.md + IDENTITY.md → role
        role=role,
        # AGENTS.md 红线 + 开发规范 → instructions
        instructions=instructions,
        # MEMORY.md + USER.md + 部门架构 → additional_context
        additional_context=additional_context,
        add_name_to_context=True,
        add_datetime_to_context=True,
        tools=tools,
        # agno 原生 Skills：懒加载，按需读取完整 instructions，节省 token
        skills=skills_obj,
        db=get_db(),
        # Sabio 私聊用用户 ID、群聊用群 ID 作为 user_id，分别固定映射到 direct:<用户 ID> 和 group:<群 ID>。
        # Agno 跨会话搜索按 user_id 筛选并排除当前会话，通常没有其他候选，因此只启用当前会话历史。
        add_history_to_context=True,
        num_history_runs=NUM_HISTORY_RUNS,
        max_tool_calls_from_history=MAX_TOOL_CALLS_FROM_HISTORY,
        debug_mode=DEBUG_MODE,
        telemetry=False,
        read_chat_history=True,
        read_tool_call_history=True,
        offload_tool_results=ResultStore(threshold_chars=OFFLOAD_THRESHOLD_CHARS) if OFFLOAD_TOOL_RESULTS else False,
        compaction=compaction,
    )
    return _agent


def get_agent() -> Agent:
    """返回全局 agent 单例（必须在 run() 中调用 init_agent() 后才可用）。"""
    global _agent
    if _agent is None:
        raise RuntimeError("agent 尚未初始化，请先调用 init_agent()")
    return _agent


def get_base_additional_context() -> str:
    """返回 agent 基础 additional_context（不含 learning context）。"""
    return _agent_base_additional_context
