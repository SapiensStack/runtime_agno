"""
agent/session.py — Session 消息处理（drain + cancel 模式）

负责：
- _session_queues / _session_tasks / _active_run_ids：模块级状态
- session_worker：drain 队列 → 合并处理，处理期间有新消息则 cancel 重新 drain
- enqueue_message / enqueue_messages：消息入队，按需创建 worker
"""
from __future__ import annotations

import asyncio
import logging

from sabio_client_sdk import ChatMessage, TeamchatClient, find_sabio_meta

from config import AGENT_ID, AGENT_NAME
from agent.group_response import should_respond_to_message
from agent.process import process_message, process_messages, record_messages

logger = logging.getLogger(__name__)


# ── 模块级状态 ─────────────────────────────────────────────────────────────────

# 语言偏好，由 agno_agent.py 在 init_agent 后通过 set_lang() 写入
_lang: str = "en"

# session_id → asyncio.Queue
_session_queues: dict[str, asyncio.Queue] = {}

# session_id → session_worker asyncio.Task
# 用于 /reset 指令直接 cancel 整个 worker task，触发 finally 正确清理 typing
_session_tasks: dict[str, asyncio.Task] = {}

# session_id → 当前正在执行的 run_id（保留用于日志记录）
_active_run_ids: dict[str, str] = {}

# 进程关闭 / 重启时置为 True，避免被取消的 worker 自动重建。
_shutting_down: bool = False

# 所有 session 共享 builder 中的同一个 Agno Agent。Agent 在 run 期间会修改
# model/tools/hooks 等运行态，因此不同 session 不能同时调用 process_messages。
# TODO: 改为每个 session 使用独立 Agent 运行态，并安全复用 DB/MCP 等连接资源，
# 恢复跨 session 并发；当前全局锁会让慢模型或慢工具阻塞其他 session。
# 按事件循环懒初始化，兼容测试和应用重启时创建的新 event loop。
_agent_run_lock: asyncio.Lock | None = None
_agent_run_lock_loop: asyncio.AbstractEventLoop | None = None


def _get_agent_run_lock() -> asyncio.Lock:
    """返回绑定到当前事件循环的共享 Agent run lock。"""
    global _agent_run_lock, _agent_run_lock_loop
    current_loop = asyncio.get_running_loop()
    if _agent_run_lock is None or _agent_run_lock_loop is not current_loop:
        _agent_run_lock = asyncio.Lock()
        _agent_run_lock_loop = current_loop
    return _agent_run_lock


def _is_wfe_completed_receipt(msg: ChatMessage) -> bool:
    """识别 WFE 已成功接收节点回复的 completed 回执。"""
    meta = find_sabio_meta(msg.content, "wfe", 1)
    return bool(
        meta
        and meta.fields.get("event") == "completed"
        and meta.fields.get("type") in {"task", "review"}
        and meta.fields.get("instanceId")
        and meta.fields.get("stepId")
    )


# ── Session 串行化 ─────────────────────────────────────────────────────────────

def _restart_worker_if_needed(session_id: str, q: asyncio.Queue, client: TeamchatClient) -> None:
    """如果队列里还有积压消息，重建 worker；否则从表中移除。"""
    _session_tasks.pop(session_id, None)
    if _shutting_down:
        _session_queues.pop(session_id, None)
        _active_run_ids.pop(session_id, None)
        return
    if not q.empty():
        logger.info(f"session_worker [{session_id}] 重建（队列中还有 {q.qsize()} 条消息）")
        _session_queues[session_id] = q
        task = asyncio.create_task(session_worker(session_id, q, client))
        _session_tasks[session_id] = task
    else:
        _session_queues.pop(session_id, None)
        _active_run_ids.pop(session_id, None)


def _mark_read_for_msg(client: TeamchatClient, msg: ChatMessage) -> None:
    """消息进入处理流程后立即标记已读。"""
    if msg.is_direct():
        client.sessions.mark_read("direct", msg.from_user, msg.ts)
    else:
        client.sessions.mark_read("group", msg.to, msg.ts)


async def _wait_for_interrupt(
    session_id: str, q: asyncio.Queue, client: TeamchatClient,
) -> ChatMessage:
    """从队列中持续取消息，直到拿到一条需要响应的消息。

    多成员群未 mention 的消息在此处静默入库后继续等待，不会返回给调用方。
    """
    while True:
        msg: ChatMessage = await q.get()
        if await should_respond_to_message(client, msg, AGENT_ID, AGENT_NAME):
            return msg
        await record_messages([msg])
        _mark_read_for_msg(client, msg)
        logger.debug(
            f"session_worker [{session_id}] 处理期间收到群聊非@消息，"
            f"静默入库 from={msg.from_user}"
        )


async def session_worker(session_id: str, q: asyncio.Queue, client: TeamchatClient) -> None:
    """每个 session 独立的消费者，drain + cancel 模式处理消息。

    - 每轮循环：取出第一条后 drain 队列中所有积压消息
    - 群聊未@消息走 record_messages，需推理的消息合并为一次 process_messages
    - 处理期间若有需要中断的新消息（直接消息/@mention），cancel 当前处理，回到循环顶部重新 drain
    - 群聊非@消息不中断处理，只静默入库
    """
    logger.info(f"session worker 启动: {session_id}")

    while True:
        # ── 阻塞等第一条消息 ──
        try:
            first_msg = await q.get()
        except asyncio.CancelledError:
            logger.warning(f"session_worker [{session_id}] q.get() 被 cancel，退出待重建")
            _restart_worker_if_needed(session_id, q, client)
            return

        # ── drain 队列中所有积压消息 ──
        batch: list[ChatMessage] = [first_msg]
        while not q.empty():
            try:
                batch.append(q.get_nowait())
            except asyncio.QueueEmpty:
                break

        try:
            # 以第一条需要响应的消息作为分界线：
            # - 分界线之前的未@消息：只静默写入 session history（record）
            # - 分界线及之后的所有消息（不管是否@）：整体进行一次推理
            # 这样保证时序正确，且 agent 能看到完整上下文
            first_mention_idx = None
            for i, m in enumerate(batch):
                if await should_respond_to_message(client, m, AGENT_ID, AGENT_NAME):
                    first_mention_idx = i
                    break

            if first_mention_idx is None:
                # 全部是群聊未@消息，只 record
                for m in batch:
                    await record_messages([m])
                # 只需对最后一条标记已读，ts 递增，前面的自然被覆盖
                _mark_read_for_msg(client, batch[-1])
            else:
                # 分界线之前：record
                for m in batch[:first_mention_idx]:
                    await record_messages([m])
                if first_mention_idx > 0:
                    _mark_read_for_msg(client, batch[first_mention_idx - 1])

                # 分界线及之后：整体推理
                to_process = batch[first_mention_idx:]
                # 消息进入处理流程，立即标记已读
                _mark_read_for_msg(client, to_process[-1])

                process_task = asyncio.create_task(
                    _run_process_with_busy(client, to_process, _lang)
                )
                # 直接监听队列：有新消息入队时 _wait_for_interrupt 会完成
                # 群聊非@消息在 _wait_for_interrupt 内部静默入库，不触发中断
                watcher_task = asyncio.create_task(
                    _wait_for_interrupt(session_id, q, client)
                )

                done, _pending = await asyncio.wait(
                    {process_task, watcher_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )

                if watcher_task in done:
                    # 新消息到达 → cancel 当前处理
                    process_task.cancel()
                    await asyncio.gather(process_task, return_exceptions=True)
                    # 被中断的消息静默写入 session 历史，确保后续推理能看到
                    await record_messages(to_process)
                    # 新消息放回队列，下一轮 drain 取到后正常推理
                    q.put_nowait(watcher_task.result())
                    logger.info(
                        f"session_worker [{session_id}] 处理被新消息打断，"
                        f"{len(to_process)} 条消息已写入历史，回到 drain"
                    )
                    continue
                else:
                    # 正常完成
                    watcher_task.cancel()
                    if process_task.exception():
                        logger.exception(
                            f"session_worker [{session_id}] process_messages 异常",
                            exc_info=process_task.exception(),
                        )

        except asyncio.CancelledError:
            if _shutting_down:
                logger.debug(f"session_worker [{session_id}] 被 cancel（进程关闭）")
            else:
                logger.warning(f"session_worker [{session_id}] 被 cancel，退出待重建")
                _restart_worker_if_needed(session_id, q, client)
            return
        except Exception as e:
            logger.exception(f"session_worker [{session_id}] 未捕获异常: {e}")


async def _run_process_with_busy(
    client: TeamchatClient, msgs: list[ChatMessage], lang: str,
) -> None:
    """在 busy_scope 内串行调用共享 Agent 的 process_messages。"""
    async with client.busy_scope():
        async with _get_agent_run_lock():
            await process_messages(client, msgs, lang=lang)


def get_session_task(session_id: str) -> "asyncio.Task | None":
    """返回指定 session 的 worker task（不存在则返回 None）。"""
    return _session_tasks.get(session_id)


def get_active_run_id(session_id: str) -> "str | None":
    """返回指定 session 当前正在执行的 run_id（不存在则返回 None）。"""
    return _active_run_ids.get(session_id)


def set_lang(lang: str) -> None:
    """设置系统消息语言偏好（由 agno_agent.py 启动时调用）。"""
    global _lang
    _lang = lang


async def enqueue_message(msg: ChatMessage, client: TeamchatClient) -> None:
    """将单条消息投入对应 session 的队列，按需创建 worker。"""
    await enqueue_messages([msg], client)


async def enqueue_messages(msgs: list[ChatMessage], client: TeamchatClient) -> None:
    """将多条消息批量投入对应 session 的队列，按需创建 worker。

    所有消息在创建/唤醒 worker 之前一次性入队，确保 session_worker
    首次 drain 就能捞到全部消息并合并为一次推理，避免逐条入队反复
    触发 drain+cancel 循环。
    """
    if _shutting_down:
        logger.info("agent 正在关闭，忽略新消息入队")
        return

    # 按 session 分组，过滤掉不需要入队的消息
    by_session: dict[str, list[ChatMessage]] = {}
    for msg in msgs:
        if _is_wfe_completed_receipt(msg):
            # TODO: 后续按产品语义补充 Agno runtime 对 WFE completed 回执的处理逻辑。
            logger.debug("忽略 WFE completed 回执: message_id=%s", msg.id)
            continue
        session_id = f"direct:{msg.from_user}" if msg.is_direct() else f"group:{msg.to}"
        by_session.setdefault(session_id, []).append(msg)

    for session_id, batch in by_session.items():
        q = _session_queues.get(session_id)
        if q is None:
            q = asyncio.Queue()
            _session_queues[session_id] = q

        # 先把所有消息放入队列
        for m in batch:
            await q.put(m)

        # reset/clear 取消期间可能短暂留下 queue，但对应 worker 已经结束。
        # 入队时主动校验 worker 存活状态，避免消息进入无消费者的陈旧队列。
        worker_task = _session_tasks.get(session_id)
        if worker_task is None or worker_task.done():
            logger.info(
                "session worker 缺失或已结束，重新创建: session=%s queue_size=%s",
                session_id,
                q.qsize(),
            )
            _session_tasks[session_id] = asyncio.create_task(session_worker(session_id, q, client))


async def shutdown_session_workers(timeout: float = 20.0) -> None:
    """取消并等待所有 session worker 结束，用于进程重启/关闭。"""
    global _shutting_down
    _shutting_down = True
    tasks = [task for task in _session_tasks.values() if not task.done()]
    if tasks:
        logger.info(f"正在停止 {len(tasks)} 个 session worker...")
        for task in tasks:
            task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning(f"等待 session worker 退出超时（{timeout}s），继续关闭")
    _session_tasks.clear()
    _session_queues.clear()
    _active_run_ids.clear()
