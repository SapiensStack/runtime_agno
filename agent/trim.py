"""
agent/trim.py — Session runs 定时裁剪

agno 把整个 session 的历史 runs 存在一个 JSONB 字段里，每次 arun 都全量 load/upsert。
runs 越多，反序列化和 DB 读写开销越大。这里起一个后台任务定期裁剪，只保留最近 N 条，
控制 JSONB 字段大小，避免随对话轮次线性膨胀影响 ReAct 循环性能。
"""
from __future__ import annotations

import asyncio
import logging

from config import DB_URL, RUNS_TRIM_KEEP, RUNS_TRIM_INTERVAL

logger = logging.getLogger(__name__)


async def _trim_session_runs_task() -> None:
    """
    后台定时任务：裁剪 session 表中过长的 runs JSONB 数组。

    对每个 runs 条数超过 _RUNS_TRIM_KEEP 的 session，只保留最近 _RUNS_TRIM_KEEP 条
    （按 run 对象内的 created_at 字段倒序取，兼容 created_at 为 int 或 str 两种格式）。

    使用 asyncio.to_thread 把同步 SQLAlchemy 操作卸载到线程池，不阻塞事件循环。
    """
    from sqlalchemy import create_engine, text as sa_text

    # 复用同一个 engine（轻量，只在第一次调用时创建）
    _engine = create_engine(DB_URL, pool_pre_ping=True)

    async def _do_trim() -> None:
        def _sync_trim() -> int:
            sql = sa_text("""
                UPDATE agno_sessions
                SET runs = (
                    SELECT jsonb_agg(r ORDER BY
                        CASE
                            WHEN jsonb_typeof(r->'created_at') = 'number'
                            THEN (r->>'created_at')::bigint
                            ELSE 0
                        END ASC
                    )
                    FROM (
                        SELECT r
                        FROM jsonb_array_elements(runs) AS r
                        ORDER BY
                            CASE
                                WHEN jsonb_typeof(r->'created_at') = 'number'
                                THEN (r->>'created_at')::bigint
                                ELSE 0
                            END DESC
                        LIMIT :keep
                    ) sub
                ),
                updated_at = extract(epoch from now())::bigint
                WHERE jsonb_array_length(runs) > :keep
            """)
            with _engine.begin() as conn:
                result = conn.execute(sql, {"keep": RUNS_TRIM_KEEP})
                return result.rowcount

        affected = await asyncio.to_thread(_sync_trim)
        if affected > 0:
            logger.info(f"[trim_runs] 已裁剪 {affected} 个 session 的 runs（保留最近 {RUNS_TRIM_KEEP} 条）")

    logger.info(f"[trim_runs] 后台裁剪任务已启动，间隔={RUNS_TRIM_INTERVAL}s，保留={RUNS_TRIM_KEEP}条/session")
    while True:
        try:
            await _do_trim()
        except Exception as e:
            logger.warning(f"[trim_runs] 裁剪失败（不影响主流程）: {e}")
        await asyncio.sleep(RUNS_TRIM_INTERVAL)


def start_task() -> asyncio.Task:
    """在事件循环中创建 trim 后台任务（在 run() 里调用）。"""
    return asyncio.create_task(_trim_session_runs_task())
