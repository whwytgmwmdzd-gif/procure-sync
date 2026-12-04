"""工具调用日志写入与查询，只访问 ai schema。"""

import json
import logging
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

# 日志失败不能影响工具本身，因此只记录服务日志。
logger = logging.getLogger(__name__)


def summarize_arguments(arguments: Any, limit: int = 1000) -> Any:
    """截断过长参数，既保留排障信息也避免把大段业务内容落库。"""
    text = json.dumps(arguments, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return arguments if isinstance(arguments, (dict, list)) else {"value": arguments}
    return {"summary": text[:limit] + "…"}


async def record_trace(
    pool: AsyncConnectionPool,
    trace_id: str,
    tool_name: str,
    arguments: Any,
    status: str,
    duration_ms: int,
    token_usage: int | None = None,
    error: dict[str, Any] | None = None,
) -> None:
    """写入一条工具调用记录；数据库异常只记服务日志，不打断对话。"""
    if pool is None:
        # 评估与单元测试可以不依赖数据库，调用日志直接跳过。
        return
    try:
        async with pool.connection() as connection:
            await connection.execute(
                """
                INSERT INTO ai.tool_traces
                    (id, trace_id, tool_name, arguments, status, duration_ms, token_usage, error)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    uuid4(),
                    trace_id,
                    tool_name,
                    Jsonb(summarize_arguments(arguments)),
                    status,
                    duration_ms,
                    token_usage,
                    Jsonb(error) if error else None,
                ),
            )
    except Exception:
        logger.warning(
            "工具调用日志写入失败：trace_id=%s tool=%s", trace_id, tool_name, exc_info=True
        )


async def recent_traces(pool: AsyncConnectionPool, limit: int = 20) -> list[dict[str, Any]]:
    """返回最近工具调用记录，默认 20 条供开发面板排查。"""
    async with pool.connection() as connection:
        cursor = await connection.execute(
            """
            SELECT id, trace_id, tool_name, arguments, status, duration_ms,
                   token_usage, error, created_at
            FROM ai.tool_traces
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
    return [
        {
            "id": str(row["id"]),
            "trace_id": row["trace_id"],
            "tool_name": row["tool_name"],
            "arguments": row["arguments"],
            "status": row["status"],
            "duration_ms": row["duration_ms"],
            "token_usage": row["token_usage"],
            "error": row["error"],
            "created_at": row["created_at"].isoformat(),
        }
        for row in rows
    ]
