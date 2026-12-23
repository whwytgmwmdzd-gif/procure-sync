"""写操作确认回执：三态结果、确认人审计与未知结果人工处置。"""

import logging
from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)

# 回执状态固定为生命周期 + 执行三态，前端与统计口径共用。
RECEIPT_STATUSES = {
    "pending_confirmation",
    "succeeded",
    "failed",
    "unknown",
    "cancelled",
    "expired",
}


def _iso(value: Any) -> str:
    """把数据库时间列转换为前端稳定的 ISO 字符串。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _row_to_receipt(row: dict[str, Any]) -> dict[str, Any]:
    """统一数据库行与内存记录的对外字段，避免两套返回结构。"""
    return {
        "id": str(row["id"]),
        "run_id": str(row.get("run_id") or ""),
        "thread_id": str(row.get("thread_id") or ""),
        "idempotency_key": str(row.get("idempotency_key") or ""),
        "tool_name": row["tool_name"],
        "action": str(row.get("action") or ""),
        "status": row["status"],
        "confirmed_by": str(row.get("confirmed_by") or ""),
        "confirmed_by_name": str(row.get("confirmed_by_name") or ""),
        "confirmed_role": str(row.get("confirmed_role") or ""),
        "confirmed_at": _iso(row.get("confirmed_at")),
        "params": row.get("params") or {},
        "preview": row.get("preview") or {},
        "result": row.get("result"),
        "error": row.get("error"),
        "result_ref": str(row.get("result_ref") or ""),
        "source_scope": str(row.get("source_scope") or ""),
        "resolution": str(row.get("resolution") or ""),
        "resolved_by": str(row.get("resolved_by") or ""),
        "resolved_by_name": str(row.get("resolved_by_name") or ""),
        "resolved_at": _iso(row.get("resolved_at")),
        "resolution_note": str(row.get("resolution_note") or ""),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


class ToolReceiptStore:
    """写操作回执仓库；生产写 ai.tool_receipts，单测写进程内列表。"""

    def __init__(self, pool: AsyncConnectionPool | None = None):
        """连接池为空时使用内存记录，保证离线单测与评估不依赖数据库。"""
        self.pool = pool
        self._items: list[dict[str, Any]] = []

    async def create_pending(
        self,
        *,
        idempotency_key: str,
        run_id: str,
        thread_id: str,
        tool_name: str,
        action: str,
        source_scope: str,
        params: dict[str, Any],
        preview: dict[str, Any],
    ) -> dict[str, Any]:
        """签发确认凭证时登记待确认回执；幂等键重复时返回已有记录。"""
        existing = await self.find_by_idempotency_key(idempotency_key)
        if existing:
            return existing
        row = {
            "id": str(uuid4()),
            "run_id": run_id,
            "thread_id": thread_id,
            "idempotency_key": idempotency_key,
            "tool_name": tool_name,
            "action": action,
            "status": "pending_confirmation",
            "confirmed_by": "",
            "confirmed_by_name": "",
            "confirmed_role": "",
            "confirmed_at": None,
            "params": params,
            "preview": preview,
            "result": None,
            "error": None,
            "result_ref": "",
            "source_scope": source_scope,
            "resolution": "",
            "resolved_by": "",
            "resolved_by_name": "",
            "resolved_at": None,
            "resolution_note": "",
            "created_at": datetime.now().astimezone(),
            "updated_at": datetime.now().astimezone(),
        }
        if self.pool is None:
            self._items.append(row)
            return _row_to_receipt(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO ai.tool_receipts
                    (id, run_id, thread_id, idempotency_key, tool_name, action, status,
                     params, preview, source_scope)
                VALUES (%s, %s, %s, %s, %s, %s, 'pending_confirmation', %s, %s, %s)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING *
                """,
                (
                    row["id"],
                    run_id,
                    thread_id,
                    idempotency_key,
                    tool_name,
                    action,
                    Jsonb(params),
                    Jsonb(preview),
                    source_scope,
                ),
            )
            saved = await cursor.fetchone()
        if saved:
            return _row_to_receipt(saved)
        return (await self.find_by_idempotency_key(idempotency_key)) or {}

    async def mark_decision(
        self,
        *,
        idempotency_key: str,
        status: str,
        confirmed_by: str = "",
        confirmed_by_name: str = "",
        confirmed_role: str = "",
        result: Any = None,
        error: Any = None,
        result_ref: str = "",
    ) -> dict[str, Any] | None:
        """确认后写入三态结果与确认人、时间、角色。"""
        if status not in RECEIPT_STATUSES:
            raise ValueError(f"不支持的回执状态：{status}")
        if self.pool is None:
            for row in self._items:
                if row["idempotency_key"] != idempotency_key:
                    continue
                row.update(
                    {
                        "status": status,
                        "confirmed_by": confirmed_by,
                        "confirmed_by_name": confirmed_by_name,
                        "confirmed_role": confirmed_role,
                        "confirmed_at": datetime.now().astimezone(),
                        "result": result,
                        "error": error,
                        "result_ref": result_ref,
                        "updated_at": datetime.now().astimezone(),
                    }
                )
                return _row_to_receipt(row)
            return None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.tool_receipts
                SET status = %s, confirmed_by = %s, confirmed_by_name = %s,
                    confirmed_role = %s, confirmed_at = now(),
                    result = %s, error = %s, result_ref = %s, updated_at = now()
                WHERE idempotency_key = %s
                RETURNING *
                """,
                (
                    status,
                    confirmed_by,
                    confirmed_by_name,
                    confirmed_role,
                    Jsonb(result) if result is not None else None,
                    Jsonb(error) if error is not None else None,
                    result_ref,
                    idempotency_key,
                ),
            )
            saved = await cursor.fetchone()
        return _row_to_receipt(saved) if saved else None

    async def find_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        """按幂等键查回执，用于重复提交保护和确认恢复。"""
        if not idempotency_key:
            return None
        if self.pool is None:
            for row in self._items:
                if row["idempotency_key"] == idempotency_key:
                    return _row_to_receipt(row)
            return None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM ai.tool_receipts WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            row = await cursor.fetchone()
        return _row_to_receipt(row) if row else None

    async def get(self, receipt_id: str) -> dict[str, Any] | None:
        """按回执 ID 读取详情，供管理页抽屉展示。"""
        if self.pool is None:
            return next(
                (_row_to_receipt(row) for row in self._items if row["id"] == receipt_id),
                None,
            )
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM ai.tool_receipts WHERE id = %s",
                (receipt_id,),
            )
            row = await cursor.fetchone()
        return _row_to_receipt(row) if row else None

    async def list(
        self,
        *,
        status: str = "",
        tool_name: str = "",
        user_id: str = "",
        start: datetime | None = None,
        end: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """按状态、工具、确认人和时间筛选回执，返回分页结果。"""
        if self.pool is None:
            items = [
                _row_to_receipt(row)
                for row in self._items
                if (not status or row["status"] == status)
                and (not tool_name or row["tool_name"] == tool_name)
                and (not user_id or row["confirmed_by"] == user_id)
                and (start is None or _row_time(row) >= start)
                and (end is None or _row_time(row) <= end)
            ]
            items.sort(key=lambda item: item["created_at"], reverse=True)
            total = len(items)
            offset = (page - 1) * page_size
            return {
                "items": items[offset : offset + page_size],
                "total": total,
                "page": page,
                "page_size": page_size,
            }
        clauses = ["1 = 1"]
        values: list[Any] = []
        if status:
            clauses.append("status = %s")
            values.append(status)
        if tool_name:
            clauses.append("tool_name = %s")
            values.append(tool_name)
        if user_id:
            clauses.append("confirmed_by = %s")
            values.append(user_id)
        if start is not None:
            clauses.append("created_at >= %s")
            values.append(start)
        if end is not None:
            clauses.append("created_at <= %s")
            values.append(end)
        where = " AND ".join(clauses)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                f"SELECT COUNT(*) AS total FROM ai.tool_receipts WHERE {where}",
                tuple(values),
            )
            total = int((await cursor.fetchone())["total"])
            cursor = await connection.execute(
                f"""
                SELECT * FROM ai.tool_receipts
                WHERE {where}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                (*values, page_size, (page - 1) * page_size),
            )
            rows = await cursor.fetchall()
        return {
            "items": [_row_to_receipt(row) for row in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    async def resolve_unknown(
        self,
        *,
        receipt_id: str,
        resolution: str,
        note: str,
        admin_id: str,
        admin_name: str,
    ) -> tuple[str, dict[str, Any] | None]:
        """只允许处置 unknown 回执；成功返回 updated，重复处置返回 conflict。"""
        if resolution not in {"succeeded", "failed"}:
            raise ValueError("人工处置必须是成功或失败")
        if self.pool is None:
            for row in self._items:
                if row["id"] != receipt_id:
                    continue
                if row["status"] != "unknown":
                    return "conflict", _row_to_receipt(row)
                row.update(
                    {
                        "status": resolution,
                        "resolution": resolution,
                        "resolved_by": admin_id,
                        "resolved_by_name": admin_name,
                        "resolved_at": datetime.now().astimezone(),
                        "resolution_note": note,
                        "updated_at": datetime.now().astimezone(),
                    }
                )
                return "ok", _row_to_receipt(row)
            return "missing", None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM ai.tool_receipts WHERE id = %s FOR UPDATE",
                (receipt_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return "missing", None
            if row["status"] != "unknown":
                return "conflict", _row_to_receipt(row)
            cursor = await connection.execute(
                """
                UPDATE ai.tool_receipts
                SET status = %s, resolution = %s, resolved_by = %s,
                    resolved_by_name = %s, resolved_at = now(),
                    resolution_note = %s, updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (resolution, resolution, admin_id, admin_name, note, receipt_id),
            )
            saved = await cursor.fetchone()
        return "ok", _row_to_receipt(saved)


def _row_time(row: dict[str, Any]) -> datetime:
    """内存记录统一取 created_at，保证筛选逻辑与数据库一致。"""
    value = row.get("created_at")
    return value if isinstance(value, datetime) else datetime.min


# 进程级默认回执仓库；生产环境由应用启动时切换为数据库实现。
_store = ToolReceiptStore()


def configure_receipt_store(store: ToolReceiptStore) -> None:
    """应用启动或测试替换共享回执仓库。"""
    global _store
    _store = store


def get_receipt_store() -> ToolReceiptStore:
    """供运行时与管理 API 共用同一条确认回执链路。"""
    return _store
