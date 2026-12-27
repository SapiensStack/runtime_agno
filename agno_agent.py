"""
Agno Researcher Agent × TeamChat 集成

启动后自动连接 TeamChat，收到私聊消息（或群聊 @researcher）时，
调用 Agno researcher agent 推理并回复。

用法：
    python agno_agent.py

环境变量（.env 或直接 export），所有变量以 AGNO_ 为前缀避免与宿主机 / 其他项目冲突：
    AGNO_TEAMCHAT_SERVER_URL  TeamChat 服务地址
    AGNO_TEAMCHAT_TOKEN        researcher agent 的 api_token
    AGNO_TEAMCHAT_AGENT_ID     researcher agent 的账号 ID
    AGNO_TEAMCHAT_AGENT_NAME   researcher agent 的显示名称
    AGNO_API_KEY               主模型 API Key（必填）
    AGNO_MODEL                 主模型（必填，格式：provider:model_id）
    AGNO_LLM_BASE_URL          自建 OpenAI-compatible LLM 服务地址（AGNO_MODEL=custom:{modelName} 时必填）
    AGNO_LEARNING_API_KEY      Learning 模型 API Key（可选，不填则使用 AGNO_API_KEY）
    AGNO_LEARNING_MODEL        Learning 模型（可选，不填则使用 AGNO_MODEL）
    AGNO_LEARNING_ENABLED      是否启用 Learning（1/true/yes 开启，默认关闭）
    AGNO_DB_HOST               Postgres 主机地址
    AGNO_DB_PORT               Postgres 端口号
    AGNO_DB_USER               Postgres 用户名
    AGNO_DB_PASSWORD           Postgres 密码
    # DB_NAME 不需要配置，自动取 AGNO_TEAMCHAT_AGENT_ID 作为数据库名
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import sys
import openlit

import agno
from agno.run.cancel import acancel_run as agno_acancel_run

from sabio_client_sdk import (
    ChatMessage, SendMessageOptions, TeamchatClient,
    append_sabio_meta, build_sabio_meta, find_sabio_meta, strip_sabio_meta,
)
from startup.report_tools import report_tools
from startup.fetch_config import fetch_runtime_config
from i18n.messages import get_msg
from agent.builder import (
    close_managed_mcp_tools,
    connect_managed_mcp_tools,
    ensure_database,
    init_agent,
)
from agent.learning import is_enabled as _learning_is_enabled
from agent.learning import startup as _learning_startup
from agent.learning import start_consumer as _learning_start_consumer
from agent.group_response import should_respond_to_message
from agent.trim import start_task as _trim_start_task
from agent.otel import patch_otel_unicode as _patch_otel_unicode
from agent.session import get_session_task, get_active_run_id, enqueue_message, enqueue_messages, set_lang
from agent.session import shutdown_session_workers
from agent.stream_buffer import is_marker, handle_marker
from config import (
    SERVER_URL, API_TOKEN, AGENT_ID, AGENT_NAME,
    DB_URL, TC_IMAGE_NAME, TC_IMAGE_TAG, AGNO_LOG_LEVEL,
    CATCH_UP_UNREAD_ENABLED, CATCH_UP_UNREAD_MAX_AGE_MS,
    CATCH_UP_UNREAD_MAX_PER_SESSION, CATCH_UP_UNREAD_CONCURRENCY,
)

_LOG_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
    "NOTSET": logging.NOTSET,
    "OFF": logging.CRITICAL + 1,
}


def _resolve_log_level(level_name: str | None, default: int) -> int:
    if not level_name:
        return default
    return _LOG_LEVELS.get(level_name.strip().upper(), default)


logging.basicConfig(
    level=_resolve_log_level(AGNO_LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)
if AGNO_LOG_LEVEL and AGNO_LOG_LEVEL.strip().upper() not in _LOG_LEVELS:
    logger.warning("Invalid AGNO_LOG_LEVEL=%r, fallback to INFO", AGNO_LOG_LEVEL)

AGNO_VERSION = agno.__version__


def _is_restart_command(content: str) -> bool:
    """识别系统重启命令：只接受 sabio://agent/v1?command=restart。"""
    meta = find_sabio_meta(content, "agent", 1)
    return bool(meta and meta.fields.get("command") == "restart")


async def _catch_up_unread(
    client: TeamchatClient,
    max_age_ms: int = 3_600_000,
    max_per_session: int = 100,
    concurrency: int = 2,
) -> int:
    """拉取所有会话未读消息，通过 enqueue_messages 批量分发。返回处理条数。

    concurrency 控制同时处理的会话数（默认 2），避免重启瞬间大量 LLM
    请求触发限流。同一会话内的消息通过 enqueue_messages 一次性批量入队，
    让 session_worker 首次 drain 就能捞到所有 catch-up 消息并合并为一次推理；
    会话之间通过 semaphore 控制并发数。
    """
    import time as _time
    my_id = client.sessions.get_my_id()
    now_ms = int(_time.time() * 1000)
    min_ts = now_ms - max_age_ms
    counter = {"total": 0}

    # Agent 恢复只需要已读位置和未读数，跳过面向 UI 的 mention 计算。
    read_status = await client.sessions.sync_read_status(lightweight=True)
    sem = asyncio.Semaphore(concurrency)

    async def _process_session(key: str, item: dict) -> None:
        async with sem:
            parts = key.split(":", 1)
            if len(parts) != 2:
                return
            kind, peer_id = parts
            if kind not in ("direct", "group"):
                return

            last_read_at = item.get("lastReadAt", 0)
            effective_last_read_at = max(last_read_at, min_ts)

            try:
                msgs = await client.sessions.fetch_messages(
                    kind, peer_id,
                    include_unread=True,
                    last_read_at=effective_last_read_at,
                    limit=max_per_session,
                )
            except Exception as e:
                logger.warning(f"[catch-up] 拉取 {key} 消息失败: {e}")
                return

            # 先收集需要处理的消息，再通过 enqueue_messages 一次性批量入队
            to_enqueue: list[ChatMessage] = []
            for msg in msgs:
                if my_id and msg.from_user == my_id:
                    continue
                if msg.ts <= last_read_at:
                    continue
                if msg.ts <= min_ts:
                    continue
                to_enqueue.append(msg)

            if to_enqueue:
                await enqueue_messages(to_enqueue, client)
                counter["total"] += len(to_enqueue)

    tasks = []
    for key, item in read_status.items():
        if item.get("unreadCount", 0) <= 0:
            continue
        tasks.append(_process_session(key, item))

    await asyncio.gather(*tasks)
    logger.info(f"[catch-up] 完成，共处理 {counter['total']} 条未读消息")
    return counter["total"]


# ── TeamChat 集成主逻辑 ──────────────────────────────────

async def _cancel_background_tasks(tasks: list[asyncio.Task]) -> None:
    pending = [task for task in tasks if not task.done()]
    if not pending:
        return
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)


async def _clear_session_history(session_id: str) -> int:
    """删除当前 agent 数据库中的指定 session 历史，返回删除行数。"""
    from sqlalchemy import create_engine, text as sa_text

    def _sync_delete() -> int:
        engine = create_engine(DB_URL, pool_pre_ping=True)
        try:
            with engine.begin() as conn:
                result = conn.execute(
                    sa_text("DELETE FROM agno_sessions WHERE session_id = :session_id"),
                    {"session_id": session_id},
                )
                return int(result.rowcount or 0)
        finally:
            engine.dispose()

    return await asyncio.to_thread(_sync_delete)


async def run() -> int:
    restart_event = asyncio.Event()
    background_tasks: list[asyncio.Task] = []
    client: TeamchatClient | None = None

    # 初始化 OpenLIT 可观测性（OTEL 环境变量由 .env 注入，无则静默跳过）
    # disable_metrics=True：Langfuse OTLP 端点不支持 /v1/metrics，只保留 traces 上报
    openlit.init(disable_metrics=True)

    # 拦截器：修复 openlit 将中文 unicode 转义的问题
    # openlit 序列化 gen_ai.system_instructions 时用了 ensure_ascii=True，导致中文变成 \uXXXX
    # 这里在 OTEL TracerProvider 加一个 SpanProcessor，在 span 结束时将其 decode 回中文
    _patch_otel_unicode()

    ensure_database(DB_URL)

    from sabio_client_sdk.rest import HttpClient
    _http = HttpClient(SERVER_URL, timeout=30.0)
    _http.set_api_token(API_TOKEN)
    _http.set_runtime('agno', AGNO_VERSION)

    # 1. 上报工具列表（失败不影响主流程）
    await report_tools(_http)

    # 2. 拉取运行时配置，初始化 agent 单例
    runtime_config = await fetch_runtime_config(
        _http,
        agno_version=AGNO_VERSION,
        image_name=TC_IMAGE_NAME,
        image_tag=TC_IMAGE_TAG,
    )
    if runtime_config is None:
        raise RuntimeError("运行时配置拉取失败，启动终止")
    agent = await init_agent(runtime_config)
    set_lang(runtime_config.lang)

    # 初始化 learning queue 和 machine（必须在事件循环启动后创建 Queue）
    _learning_startup()

    await _http.close()

    client = TeamchatClient(
        server_url=SERVER_URL,
        runtime='agno',
        runtime_version=AGNO_VERSION,
        log_level=AGNO_LOG_LEVEL,
    )

    @client.on_message
    async def handle(msg: ChatMessage) -> None:
        # ── stream event marker 处理 ──────────────────────────────────────────
        # 其他 agent 发来的流式消息通过 marker 通道分片传输，
        # 只收集 content_delta，等 run_completed 后拼接成完整内容再处理。
        # 非 content_delta 的 marker（run_started / tool_call_* / run_error / reasoning_delta）
        # 一律丢弃，不入队。
        if is_marker(str(msg.content)):
            kind_val = "direct" if msg.is_direct() else "group"
            result = handle_marker(str(msg.content), msg.from_user, kind_val, msg.to)
            if result is None:
                # buffer 中（content_delta）或忽略的事件类型，无需处理
                return
            # run_completed：result = (from_user, kind, to, full_content)
            _from_user, _kind_str, _to_str, full_content = result
            # 用拼接好的完整内容替换 msg.content，继续走下面的常规处理逻辑
            msg = dataclasses.replace(msg, content=full_content)

        # Sabio broadcast 发出的系统消息用于控制 agent 生命周期；
        # 重启判断统一收敛到 _is_restart_command，避免这里继续散写协议正则。
        if msg.from_user == "system":
            if _is_restart_command(str(msg.content)):
                logger.warning("收到系统重启指令，agno-agent 将清理任务后以退出码 75 退出...")
                restart_event.set()
                return
            # 非重启系统通知：先回执，再走正常消息处理流程
            broadcast_meta = find_sabio_meta(str(msg.content), "broadcast", 1)
            broadcast_id = broadcast_meta.fields.get("broadcastId") if broadcast_meta else None
            ack_content = "已收到系统通知"
            if broadcast_id:
                ack_content = append_sabio_meta(ack_content, build_sabio_meta("broadcast", {"broadcastId": broadcast_id}))
            await client.send_message(SendMessageOptions(kind="direct", to="system", content=ack_content))
            logger.info(f"[system] 已发送系统通知回执 broadcastId={broadcast_id}")
            # 去除 sabio meta token，避免将协议标记投递给 LLM
            msg = dataclasses.replace(msg, content=strip_sabio_meta(str(msg.content)))

        is_direct = msg.is_direct()
        mentions = msg.mentions_me(AGENT_ID, AGENT_NAME)
        should_respond = await should_respond_to_message(client, msg, AGENT_ID, AGENT_NAME)
        logger.info(f"[handle] 收到消息 from={msg.from_user} to={msg.to} is_direct={is_direct} mentions_me={mentions} should_respond={should_respond} content_preview={str(msg.content)[:60]!r}")
        # 群聊：双成员群直接响应；多成员群未被 @ 时仅静默记录到 session 历史
        # 注意：必须走 enqueue_message 进入队列，而非 create_task 绕开队列，
        # 否则与后续 @消息 的 arun() 并发写入 session，顺序无法保证。
        if not should_respond:
            logger.info(f"[handle] 多成员群聊未被@，enqueue 静默记录")
            await enqueue_message(msg, client)
            return

        content = strip_sabio_meta(msg.clean_content(AGENT_ID, AGENT_NAME)).strip()

        # /reset 指令：立即 cancel session_worker task，不入队
        # 必须绕开 session_worker 队列：session_worker 是串行的，
        # /reset 若入队，要等当前 arun 跑完才能执行，等于没有效果。
        # 直接 cancel task 会向 process_message 里的 await 注入 CancelledError，
        # 触发 finally 块正确停止 typing heartbeat 并发送 typing stop。
        if content == "/reset":
            reply_to = msg.from_user if msg.is_direct() else msg.to
            session_id = f"direct:{msg.from_user}" if msg.is_direct() else f"group:{msg.to}"
            worker_task = get_session_task(session_id)
            run_id = get_active_run_id(session_id)
            if worker_task and not worker_task.done():
                logger.info(f"[reset] cancel session_worker task session={session_id} run_id={run_id}")
                # 双保险机制：
                # 1. agno_acancel_run：在 agno ReAct 循环的 await 检查点之间优雅退出，
                #    让 agno 走 RunCancelled 流程，session 状态干净（有 run_id 时才调）
                # 2. task.cancel()：asyncio 层面强制注入 CancelledError，
                #    确保即使卡在 LLM 流式 HTTP 长时间无 chunk 时也能立即中断
                if run_id:
                    try:
                        await agno_acancel_run(run_id)
                        logger.info(f"[reset] agno_acancel_run called for run_id={run_id}")
                    except Exception as e:
                        logger.warning(f"[reset] agno_acancel_run 失败（不影响 task.cancel）: {e}")
                worker_task.cancel()
                try:
                    await asyncio.wait_for(worker_task, timeout=5.0)
                except asyncio.TimeoutError:
                    logger.warning(f"[reset] 等待 session_worker 取消超时，后续入队将自动恢复 session={session_id}")
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    logger.warning(f"[reset] session_worker 取消时返回异常（继续处理）: {e}")
                await client.send_message(
                    SendMessageOptions(kind=msg.kind, to=reply_to, content=get_msg("reset_cancelled", runtime_config.lang), source_message_id=msg.id)
                )
            else:
                logger.info(f"[reset] 无活跃 worker task，session={session_id}")
                await client.send_message(
                    SendMessageOptions(kind=msg.kind, to=reply_to, content=get_msg("reset_no_task", runtime_config.lang), source_message_id=msg.id)
                )
            return

        # /clear 指令：清理当前私聊/群聊的 agno session 历史，不入队。
        # 如果同一 session 正在执行，先取消 worker，避免旧 run 结束后把脏历史写回 DB。
        if content == "/clear":
            reply_to = msg.from_user if msg.is_direct() else msg.to
            session_id = f"direct:{msg.from_user}" if msg.is_direct() else f"group:{msg.to}"
            worker_task = get_session_task(session_id)
            run_id = get_active_run_id(session_id)
            if worker_task and not worker_task.done():
                logger.info(f"[clear] cancel session_worker task before clearing session={session_id} run_id={run_id}")
                if run_id:
                    try:
                        await agno_acancel_run(run_id)
                        logger.info(f"[clear] agno_acancel_run called for run_id={run_id}")
                    except Exception as e:
                        logger.warning(f"[clear] agno_acancel_run 失败（不影响 task.cancel）: {e}")
                worker_task.cancel()
                try:
                    await asyncio.wait_for(worker_task, timeout=5.0)
                except asyncio.TimeoutError:
                    logger.warning(f"[clear] 等待 session_worker 取消超时，继续清理 session={session_id}")
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    logger.warning(f"[clear] session_worker 取消时返回异常（继续清理）: {e}")

            try:
                deleted = await _clear_session_history(session_id)
                logger.info(f"[clear] session history cleared session={session_id} deleted={deleted}")
                await client.send_message(
                    SendMessageOptions(kind=msg.kind, to=reply_to, content=get_msg("clear_done", runtime_config.lang), source_message_id=msg.id)
                )
            except Exception as e:
                logger.warning(f"[clear] 清理 session 历史失败 session={session_id}: {e}", exc_info=True)
                await client.send_message(
                    SendMessageOptions(kind=msg.kind, to=reply_to, content=get_msg("clear_failed", runtime_config.lang, error=e), source_message_id=msg.id)
                )
            return

        # 入队，由 session_worker 按序处理
        await enqueue_message(msg, client)

    # 事件日志（首次连接 + 重连 catch-up）
    _first_connected = True

    def _on_connected() -> None:
        nonlocal _first_connected
        if _first_connected:
            _first_connected = False
            logger.info(f"TeamChat 已连接，agent_id={AGENT_ID}")
        else:
            logger.info(f"TeamChat 重连成功，agent_id={AGENT_ID}")
            # TODO: 优化 catch_up_unread 的稳定性后，再评估是否默认开启。
            if CATCH_UP_UNREAD_ENABLED:
                logger.info("[catch-up] 开始追赶重连期间的未读消息")
                asyncio.ensure_future(_catch_up_unread(
                    client,
                    max_age_ms=CATCH_UP_UNREAD_MAX_AGE_MS,
                    max_per_session=CATCH_UP_UNREAD_MAX_PER_SESSION,
                    concurrency=CATCH_UP_UNREAD_CONCURRENCY,
                ))

    client.on("connected", _on_connected)
    client.on("disconnected", lambda: logger.info("TeamChat 连接断开"))
    client.on("reconnecting", lambda attempt: logger.info(f"正在重连... attempt={attempt}"))

    try:
        # MCPTools 由应用生命周期统一托管，防止任一并发 run 结束时由 Agno
        # close() 掉其他 run 正在使用的共享 MCP 连接。
        await connect_managed_mcp_tools(agent)
        await client.login_as_agent(API_TOKEN, auto_connect=True)
        logger.info(f"Researcher Agent 已启动，监听 TeamChat 消息中...")

        # TODO: 优化 catch_up_unread 的稳定性后，再评估是否默认开启。
        if CATCH_UP_UNREAD_ENABLED:
            try:
                count = await _catch_up_unread(
                    client,
                    max_age_ms=CATCH_UP_UNREAD_MAX_AGE_MS,
                    max_per_session=CATCH_UP_UNREAD_MAX_PER_SESSION,
                    concurrency=CATCH_UP_UNREAD_CONCURRENCY,
                )
                if count > 0:
                    logger.info(f"[catch-up] 已处理 {count} 条未读消息")
            except Exception as e:
                logger.warning(f"[catch-up] 拉取未读消息失败（不影响正常运行）: {e}")

        # 启动 learning 队列消费者（仅在 learning 启用时）
        if _learning_is_enabled():
            background_tasks.append(asyncio.create_task(_learning_start_consumer()))
            logger.info("[learning] 已启用，consumer 已启动")
        else:
            logger.info("[learning] 未启用（AGNO_LEARNING_ENABLED 未设置）")

        # 启动 session runs 定时裁剪后台任务
        trim_task = _trim_start_task()
        if trim_task:
            background_tasks.append(trim_task)

        # 保持运行
        await restart_event.wait()
        return 75
    finally:
        logger.info("agno-agent 正在关闭，开始清理后台任务...")
        await shutdown_session_workers()
        await _cancel_background_tasks(background_tasks)
        await close_managed_mcp_tools()
        if client is not None:
            try:
                await client.disconnect()
            except Exception as e:
                logger.debug(f"TeamChat 断开连接失败（忽略）: {e}")


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
