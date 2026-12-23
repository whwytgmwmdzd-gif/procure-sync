"""工具调用日志写入与查询，只访问 ai schema。"""

import json
import logging
from datetime import datetime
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
    receipt: dict[str, Any] | None = None,
) -> None:
    """写入一条工具调用记录；数据库异常只记服务日志，不打断对话。"""
    if pool is None:
        # 评估与单元测试可以不依赖数据库，调用日志直接跳过。
        return
    # 回执字段缺省为空串，旧调用方不传时不会破坏表结构。
    receipt = receipt or {}
    observed_at = receipt.get("observed_at")
    try:
        observed_value = datetime.fromisoformat(observed_at) if observed_at else None
    except (TypeError, ValueError):
        observed_value = None
    try:
        async with pool.connection() as connection:
            await connection.execute(
                """
                INSERT INTO ai.tool_traces
                    (id, run_id, trace_id, tool_name, arguments, status, duration_ms,
                     token_usage, error, result_ref, source_scope, observed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    uuid4(),
                    trace_id,
                    trace_id,
                    tool_name,
                    Jsonb(summarize_arguments(arguments)),
                    status,
                    duration_ms,
                    token_usage,
                    Jsonb(error) if error else None,
                    str(receipt.get("result_ref") or ""),
                    str(receipt.get("source_scope") or ""),
                    observed_value,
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
            SELECT id, COALESCE(run_id, trace_id) AS run_id, trace_id, tool_name,
                   arguments, status, duration_ms,
                   token_usage, error, result_ref, source_scope, observed_at, created_at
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
            "run_id": str(row["run_id"]) if row["run_id"] else "",
            "trace_id": row["trace_id"],
            "tool_name": row["tool_name"],
            "arguments": row["arguments"],
            "status": row["status"],
            "duration_ms": row["duration_ms"],
            "token_usage": row["token_usage"],
            "error": row["error"],
            "result_ref": row["result_ref"],
            "source_scope": row["source_scope"],
            "observed_at": row["observed_at"].isoformat() if row["observed_at"] else "",
            "created_at": row["created_at"].isoformat(),
        }
        for row in rows
    ]
