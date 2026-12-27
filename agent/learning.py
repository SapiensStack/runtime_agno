"""
agent/learning.py — 异步 Learning 队列

负责：
- _build_learning_machine：构建 LearningMachine 实例（仅 LEARNING_ENABLED 时）
- _learning_consumer：串行消费队列，调 LearningMachine.aprocess
- enqueue_learning：非阻塞投队列
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from agno.learn.config import EntityMemoryConfig, LearningMode, SessionContextConfig, UserMemoryConfig
from agno.learn.machine import LearningMachine

from config import (
    AGENT_ID,
    DEBUG_MODE,
    LEARNING_API_KEY,
    LEARNING_ENABLED,
    LEARNING_MODEL,
)
import agent.builder as _builder

logger = logging.getLogger(__name__)


# ── 模块级单例 ───────────────────────────────────────────────────────────────

_learning_machine: Optional[LearningMachine] = None
_learning_queue: asyncio.Queue  # 在 run() 里初始化，避免在事件循环启动前创建


# ── LearningMachine 构建 ─────────────────────────────────────────────────────

def _build_learning_machine() -> Optional[LearningMachine]:
    """
    构建独立的 LearningMachine 实例（仅在 LEARNING_ENABLED=true 时创建）。

    使用专用的 learning model（AGNO_LEARNING_MODEL / AGNO_LEARNING_API_KEY），
    与主 agent 的 model 完全隔离，互不占用 API 配额。
    """
    if not LEARNING_ENABLED:
        return None

    learning_model = _builder._build_model(LEARNING_MODEL, LEARNING_API_KEY)
    db = _builder.get_db()

    machine = LearningMachine(
        db=db,
        model=learning_model,
        user_memory=UserMemoryConfig(
            mode=LearningMode.ALWAYS,
            model=learning_model,
            additional_instructions=(
                "重要约束：不要在 user memory 中记录 agent 当前加载了哪些工具、"
                "工具是否可用、工具来源（MCP/agno）等运行时状态信息。"
                "工具的可用性每次启动时动态决定，存入 user memory 的工具状态会跨 session 误导 agent。"
                "只记录与用户相关的偏好、背景、习惯和长期有效的信息。"
            ),
        ),
        session_context=SessionContextConfig(
            mode=LearningMode.AGENTIC,
            model=learning_model,
            additional_instructions=(
                "重要约束：不要在 session context 中记录 agent 当前加载了哪些工具、"
                "工具是否可用、工具来源（MCP/agno）等运行时状态信息。"
                "工具的可用性每次启动时动态决定，历史记录的工具状态会误导 agent。"
                "只记录对话内容、用户意图、决策和工作进展。"
            ),
        ),
        entity_memory=EntityMemoryConfig(
            mode=LearningMode.AGENTIC,
            model=learning_model,
        ),
        debug_mode=DEBUG_MODE,
    )
    logger.info(f"[learning] LearningMachine 已创建，model={LEARNING_MODEL}")
    return machine


# ── Learning 队列消费者 ──────────────────────────────────────────────────────

async def _learning_consumer() -> None:
    """
    Learning 队列消费者（全局唯一，串行处理）。

    从 _learning_queue 取任务，调 LearningMachine.aprocess()。
    串行执行保证 learning 永远不与主 agent 并发争抢 API 资源。
    即使队列积压，也只是 learning 结果延迟写入，不影响用户对话体验。
    """
    global _learning_machine
    logger.info("[learning] consumer 已启动，等待任务...")
    while True:
        try:
            task = await _learning_queue.get()
        except asyncio.CancelledError:
            logger.info("[learning] consumer 被取消，退出")
            return

        messages = task.get("messages")
        user_id  = task.get("user_id")
        session_id = task.get("session_id")

        if not messages or _learning_machine is None:
            _learning_queue.task_done()
            continue

        try:
            logger.info(f"[learning] 开始处理 session={session_id} user={user_id} messages={len(messages)}")
            await _learning_machine.aprocess(
                messages=messages,
                user_id=user_id,
                session_id=session_id,
                agent_id=AGENT_ID,
            )
            logger.info(f"[learning] 处理完成 session={session_id}")
        except Exception as e:
            logger.warning(f"[learning] 处理失败（不影响主流程）session={session_id}: {e}")
        finally:
            _learning_queue.task_done()


# ── 启动入口 ─────────────────────────────────────────────────────────────────

def is_enabled() -> bool:
    """返回 learning 是否已初始化且可用。"""
    return LEARNING_ENABLED and _learning_machine is not None


def startup() -> None:
    """
    在 asyncio 事件循环启动后调用，初始化 learning queue 和 machine。
    仅在 LEARNING_ENABLED=true 时有效。
    """
    global _learning_queue, _learning_machine
    _learning_queue = asyncio.Queue()
    _learning_machine = _build_learning_machine()


async def start_consumer() -> None:
    """启动 learning 队列消费者 coroutine（需包装为 asyncio.Task）。"""
    await _learning_consumer()


async def build_context(user_id: str, session_id: str) -> str:
    """构建 learning context 字符串（供 process_message 在 arun 前注入 additional_context）。
    
    返回空字符串表示无可用 context（learning 未启用或 machine 未初始化）。
    """
    if _learning_machine is None:
        return ""
    return await _learning_machine.abuild_context(
        user_id=user_id,
        session_id=session_id,
        agent_id=AGENT_ID,
    ) or ""


# ── 入队接口 ─────────────────────────────────────────────────────────────────

async def enqueue_learning(messages: list, user_id: str, session_id: str) -> None:
    """将本次 run 的 messages 投入 learning 队列（非阻塞）。"""
    if not LEARNING_ENABLED or _learning_machine is None:
        return
    await _learning_queue.put({
        "messages": messages,
        "user_id":  user_id,
        "session_id": session_id,
    })
    logger.info(f"[learning] 任务已入队 session={session_id} qsize={_learning_queue.qsize()}")