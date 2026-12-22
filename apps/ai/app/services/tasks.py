"""任务实体：把一轮对话的消息、工具回执与最终单据串在同一个工单号下。"""

import logging
from typing import Any
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

# 任务记录失败不能影响对话本身，因此只写服务端日志。
logger = logging.getLogger(__name__)


def _task_id(value: str) -> UUID | None:
    """任务号来自本轮生成的 UUID，非法值直接跳过落库。"""
    try:
        return UUID(value)
    except (TypeError, ValueError):
        return None


async def start_task(
    pool: AsyncConnectionPool | None,
    task_id: str,
    thread_id: str,
    user_id: str,
    title: str,
    prompt_version: str = "",
) -> None:
    """对话开始前登记任务，记录发起人、会话线程、问题摘要与提示词版本。"""
    if pool is None:
        return
    identifier = _task_id(task_id)
    if identifier is None:
        return
    try:
        async with pool.connection() as connection:
            await connection.execute(
                """
                INSERT INTO ai.tasks
                    (id, thread_id, user_id, title, status, prompt_version)
                VALUES (%s, %s, %s, %s, 'running', %s)
                ON CONFLICT (id) DO UPDATE
                SET thread_id = EXCLUDED.thread_id,
                    user_id = EXCLUDED.user_id,
                    title = EXCLUDED.title,
                    prompt_version = EXCLUDED.prompt_version,
                    updated_at = now()
                """,
                (identifier, thread_id, user_id, (title or "")[:120], prompt_version),
            )
    except Exception:
        logger.warning("任务登记失败：task_id=%s", task_id, exc_info=True)


async def finish_task(
    pool: AsyncConnectionPool | None,
    task_id: str,
    stop_reason: str,
    status: str = "",
) -> None:
    """对话结束后写入停止原因与终态，前端据此解释本轮为什么结束。"""
    if pool is None:
        return
    identifier = _task_id(task_id)
    if identifier is None:
        return
    resolved = status or ("completed" if stop_reason in {"", "completed"} else "stopped")
    try:
        async with pool.connection() as connection:
            await connection.execute(
                """
                UPDATE ai.tasks
                SET status = %s, stop_reason = %s, updated_at = now()
                WHERE id = %s
                """,
                (resolved, stop_reason or "completed", identifier),
            )
    except Exception:
        logger.warning("任务收尾失败：task_id=%s", task_id, exc_info=True)


async def attach_result(
    pool: AsyncConnectionPool | None,
    thread_id: str,
    result_ref: str,
) -> None:
    """确认创建成功后，把业务单号回填到该会话最近一条任务上。"""
    if not pool or not thread_id or not result_ref:
        return
    try:
        async with pool.connection() as connection:
            await connection.execute(
                """
                UPDATE ai.tasks
                SET result_ref = %s, status = 'completed', updated_at = now()
                WHERE id = (
                    SELECT id FROM ai.tasks
                    WHERE thread_id = %s
                    ORDER BY created_at DESC
                    LIMIT 1
                )
                """,
                (result_ref, thread_id),
            )
    except Exception:
        logger.warning("任务回填单号失败：thread_id=%s", thread_id, exc_info=True)


async def recent_tasks(
    pool: AsyncConnectionPool, user_id: str, limit: int = 20
) -> list[dict[str, Any]]:
    """返回当前用户最近的任务，供前端展示工单状态与结果单号。"""
    async with pool.connection() as connection:
        cursor = await connection.execute(
            """
            SELECT id, thread_id, title, status, stop_reason, result_ref,
                   created_at, updated_at
            FROM ai.tasks
            WHERE user_id = %s
            ORDER BY updated_at DESC
            LIMIT %s
            """,
            (user_id, limit),
        )
        rows = await cursor.fetchall()
    return [
        {
            "id": str(row["id"]),
            "thread_id": row["thread_id"],
            "title": row["title"],
            "status": row["status"],
            "stop_reason": row["stop_reason"],
            "result_ref": row["result_ref"],
            "created_at": row["created_at"].isoformat(),
            "updated_at": row["updated_at"].isoformat(),
        }
        for row in rows
    ]


async def close_thread_task(
    pool: AsyncConnectionPool | None,
    thread_id: str,
    status: str,
    stop_reason: str = "",
) -> None:
    """取消或失效时关闭该会话最近一条任务，避免一直停在等待确认。"""
    if not pool or not thread_id:
        return
    try:
        async with pool.connection() as connection:
            await connection.execute(
                """
                UPDATE ai.tasks
                SET status = %s, stop_reason = %s, updated_at = now()
                WHERE id = (
                    SELECT id FROM ai.tasks
                    WHERE thread_id = %s
                    ORDER BY created_at DESC
                    LIMIT 1
                )
                """,
                (status, stop_reason or status, thread_id),
            )
    except Exception:
        logger.warning("任务关闭失败：thread_id=%s", thread_id, exc_info=True)
