"""全量工具调用审计：记录读写、越权、确认门禁与结果，不依赖 3A 回执。"""

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)

# 审计参数与结果只保留脱敏后的摘要，敏感字段一律替换为占位符。
SENSITIVE_KEY_PATTERN = re.compile(
    r"(password|passwd|secret|token|authorization|authorization_hash|cookie|api[_-]?key|credential)",
    re.IGNORECASE,
)


def _redact(value: Any, depth: int = 0) -> Any:
    """递归脱敏对象；限制嵌套深度，避免异常结构拖垮审计写入。"""
    if depth > 6:
        return "[结构过深已截断]"
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if SENSITIVE_KEY_PATTERN.search(key_text):
                redacted[key_text] = "[已脱敏]"
            else:
                redacted[key_text] = _redact(item, depth + 1)
        return redacted
    if isinstance(value, list):
        return [_redact(item, depth + 1) for item in value[:50]]
    if isinstance(value, tuple):
        return [_redact(item, depth + 1) for item in value[:50]]
    if isinstance(value, str):
        return value[:300] + ("…" if len(value) > 300 else "")
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:300]


def summarize_audit_payload(value: Any, limit: int = 800) -> Any:
    """生成可直接落库的参数或结果摘要；超长时仅保留截断文本。"""
    redacted = _redact(value)
    try:
        text = json.dumps(redacted, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(redacted)
    if len(text) <= limit:
        return redacted if isinstance(redacted, (dict, list)) else {"value": redacted}
    return {"summary": text[:limit] + "…"}


def _iso(value: Any) -> str:
    """把数据库时间或时间字符串统一转换为 ISO 文本。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _row_to_item(row: dict[str, Any]) -> dict[str, Any]:
    """把数据库行转换为管理员 API 使用的审计详情结构。"""
    return {
        "id": str(row.get("id") or ""),
        "created_at": _iso(row.get("created_at")),
        "user_id": str(row.get("user_id") or ""),
        "user_name": str(row.get("user_name") or ""),
        "role": str(row.get("role") or ""),
        "department": str(row.get("department") or ""),
        "tool_name": str(row.get("tool_name") or ""),
        "display": str(row.get("display") or ""),
        "read_write": str(row.get("read_write") or "read"),
        "action": str(row.get("action") or "tool_call"),
        "arguments": row.get("arguments") or {},
        "result_status": str(row.get("result_status") or ""),
        "result": row.get("result") or {},
        "error_message": str(row.get("error_message") or ""),
        "confirmation_required": bool(row.get("confirmation_required")),
        "confirmation_status": str(row.get("confirmation_status") or ""),
        "confirmed_by": str(row.get("confirmed_by") or ""),
        "confirmed_by_name": str(row.get("confirmed_by_name") or ""),
        "confirmed_role": str(row.get("confirmed_role") or ""),
        "confirmed_department": str(row.get("confirmed_department") or ""),
        "confirmed_at": _iso(row.get("confirmed_at")),
        "allowed": bool(row.get("allowed")),
        "deny_reason": str(row.get("deny_reason") or ""),
        "run_id": str(row.get("run_id") or ""),
        "trace_id": str(row.get("trace_id") or ""),
        "thread_id": str(row.get("thread_id") or ""),
        "receipt_id": str(row.get("receipt_id") or ""),
        "source_scope": str(row.get("source_scope") or ""),
        "source": str(row.get("source") or "chat"),
        "client": str(row.get("client") or ""),
        "duration_ms": int(row.get("duration_ms") or 0),
    }


class ToolAuditStore:
    """审计仓库；生产写 ai.tool_audit_logs，单测使用进程内列表。"""

    def __init__(self, pool: AsyncConnectionPool | None = None):
        """注入共享连接池；无连接池时启用内存实现。"""
        self.pool = pool
        # 内存分支仅服务单测与离线评估，不保存敏感参数原文。
        self._items: list[dict[str, Any]] = []
        self._lock = asyncio.Lock()

    async def record(
        self,
        *,
        user_id: str = "",
        user_name: str = "",
        role: str = "",
        department: str = "",
        tool_name: str = "",
        display: str = "",
        read_write: str = "read",
        action: str = "tool_call",
        arguments: Any = None,
        result_status: str = "",
        result: Any = None,
        error_message: str = "",
        confirmation_required: bool = False,
        confirmation_status: str = "",
        confirmed_by: str = "",
        confirmed_by_name: str = "",
        confirmed_role: str = "",
        confirmed_department: str = "",
        confirmed_at: datetime | None = None,
        run_id: str = "",
        trace_id: str = "",
        thread_id: str = "",
        receipt_id: str = "",
        source_scope: str = "",
        source: str = "chat",
        client: str = "",
        allowed: bool = True,
        deny_reason: str = "",
        duration_ms: int = 0,
    ) -> dict[str, Any]:
        """写入一条审计记录并返回规范化结果；调用方应捕获异常避免影响主流程。"""
        arguments_summary = summarize_audit_payload(arguments)
        result_summary = summarize_audit_payload(result if result is not None else {})
        item = {
            "id": str(uuid4()),
            "created_at": datetime.now(UTC).isoformat(),
            "user_id": str(user_id or ""),
            "user_name": str(user_name or "")[:120],
            "role": str(role or ""),
            "department": str(department or "")[:128],
            "tool_name": str(tool_name or ""),
            "display": str(display or ""),
            "read_write": "write" if read_write == "write" else "read",
            "action": str(action or "tool_call"),
            "arguments": arguments_summary,
            "result_status": str(result_status or ""),
            "result": result_summary,
            "error_message": str(error_message or "")[:1000],
            "confirmation_required": bool(confirmation_required),
            "confirmation_status": str(confirmation_status or ""),
            "confirmed_by": str(confirmed_by or ""),
            "confirmed_by_name": str(confirmed_by_name or "")[:120],
            "confirmed_role": str(confirmed_role or ""),
            "confirmed_department": str(confirmed_department or "")[:128],
            "confirmed_at": confirmed_at.isoformat() if isinstance(confirmed_at, datetime) else "",
            "allowed": bool(allowed),
            "deny_reason": str(deny_reason or "")[:200],
            "run_id": str(run_id or ""),
            "trace_id": str(trace_id or ""),
            "thread_id": str(thread_id or ""),
            "receipt_id": str(receipt_id or ""),
            "source_scope": str(source_scope or ""),
            "source": str(source or "chat"),
            "client": str(client or "")[:160],
            "duration_ms": max(0, int(duration_ms or 0)),
        }
        if self.pool is None:
            async with self._lock:
                self._items.append(item)
            return item
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO ai.tool_audit_logs
                    (id, user_id, user_name, role, department, tool_name, display,
                     read_write, action, arguments, result_status, result, error_message,
                     confirmation_required, confirmation_status, confirmed_by,
                     confirmed_by_name, confirmed_role, confirmed_department, confirmed_at,
                     allowed, deny_reason, run_id, trace_id, thread_id, receipt_id,
                     source_scope, source, client, duration_ms)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s)
                RETURNING *
                """,
                (
                    item["id"],
                    item["user_id"],
                    item["user_name"],
                    item["role"],
                    item["department"],
                    item["tool_name"],
                    item["display"],
                    item["read_write"],
                    item["action"],
                    Jsonb(item["arguments"]),
                    item["result_status"],
                    Jsonb(item["result"]),
                    item["error_message"],
                    item["confirmation_required"],
                    item["confirmation_status"],
                    item["confirmed_by"],
                    item["confirmed_by_name"],
                    item["confirmed_role"],
                    item["confirmed_department"],
                    confirmed_at,
                    item["allowed"],
                    item["deny_reason"],
                    item["run_id"],
                    item["trace_id"],
                    item["thread_id"],
                    item["receipt_id"],
                    item["source_scope"],
                    item["source"],
                    item["client"],
                    item["duration_ms"],
                ),
            )
            row = await cursor.fetchone()
        return _row_to_item(row) if row else item

    async def get(self, audit_id: str) -> dict[str, Any] | None:
        """读取单条审计详情。"""
        if self.pool is None:
            async with self._lock:
                return next((item for item in self._items if item["id"] == audit_id), None)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM ai.tool_audit_logs WHERE id = %s",
                (audit_id,),
            )
            row = await cursor.fetchone()
        return _row_to_item(row) if row else None

    @staticmethod
    def _matches(
        item: dict[str, Any],
        *,
        user_id: str,
        department: str,
        tool_name: str,
        source: str,
        result_status: str,
        allowed: bool | None,
        read_write: str,
        start: datetime | None,
        end: datetime | None,
    ) -> bool:
        """内存分支按与 SQL 相同的条件筛选审计记录。"""
        created_at = datetime.fromisoformat(item["created_at"])
        return (
            (not user_id or item["user_id"] == user_id)
            and (not department or item["department"] == department)
            and (not tool_name or item["tool_name"] == tool_name)
            and (not source or item.get("source", "chat") == source)
            and (not result_status or item["result_status"] == result_status)
            and (allowed is None or item["allowed"] is allowed)
            and (not read_write or item["read_write"] == read_write)
            and (start is None or created_at >= start)
            and (end is None or created_at <= end)
        )

    async def list(
        self,
        *,
        user_id: str = "",
        department: str = "",
        tool_name: str = "",
        source: str = "",
        result_status: str = "",
        allowed: bool | None = None,
        read_write: str = "",
        start: datetime | None = None,
        end: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """分页查询审计列表，供管理员按用户、部门、工具与结果筛选。"""
        offset = (max(1, page) - 1) * page_size
        if self.pool is None:
            async with self._lock:
                matched = [
                    item
                    for item in self._items
                    if self._matches(
                        item,
                        user_id=user_id,
                        department=department,
                        tool_name=tool_name,
                        source=source,
                        result_status=result_status,
                        allowed=allowed,
                        read_write=read_write,
                        start=start,
                        end=end,
                    )
                ]
            matched.sort(key=lambda item: item["created_at"], reverse=True)
            return {
                "items": matched[offset : offset + page_size],
                "total": len(matched),
                "page": page,
                "page_size": page_size,
            }

        clauses: list[str] = []
        params: list[Any] = []
        if user_id:
            clauses.append("user_id = %s")
            params.append(user_id)
        if department:
            clauses.append("department = %s")
            params.append(department)
        if tool_name:
            clauses.append("tool_name = %s")
            params.append(tool_name)
        if source:
            clauses.append("source = %s")
            params.append(source)
        if result_status:
            clauses.append("result_status = %s")
            params.append(result_status)
        if allowed is not None:
            clauses.append("allowed = %s")
            params.append(allowed)
        if read_write:
            clauses.append("read_write = %s")
            params.append(read_write)
        if start:
            clauses.append("created_at >= %s")
            params.append(start)
        if end:
            clauses.append("created_at <= %s")
            params.append(end)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                f"SELECT COUNT(*) AS total FROM ai.tool_audit_logs {where}",
                params,
            )
            total = int((await cursor.fetchone())["total"])
            cursor = await connection.execute(
                f"""
                SELECT * FROM ai.tool_audit_logs {where}
                ORDER BY created_at DESC, id DESC
                LIMIT %s OFFSET %s
                """,
                [*params, page_size, offset],
            )
            rows = await cursor.fetchall()
        return {
            "items": [_row_to_item(row) for row in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    async def options(self) -> dict[str, Any]:
        """返回筛选项候选值，前端无需额外扫描全量日志。"""
        if self.pool is None:
            async with self._lock:
                items = list(self._items)
            users = {
                (item["user_id"], item["user_name"])
                for item in items
                if item["user_id"]
            }
        else:
            async with self.pool.connection() as connection:
                cursor = await connection.execute(
                    """
                    SELECT DISTINCT department FROM ai.tool_audit_logs
                    WHERE department <> '' ORDER BY department
                    """
                )
                departments = [row["department"] for row in await cursor.fetchall()]
                cursor = await connection.execute(
                    """
                    SELECT DISTINCT result_status FROM ai.tool_audit_logs
                    WHERE result_status <> '' ORDER BY result_status
                    """
                )
                statuses = [row["result_status"] for row in await cursor.fetchall()]
                cursor = await connection.execute(
                    """
                    SELECT DISTINCT user_id, user_name FROM ai.tool_audit_logs
                    WHERE user_id <> '' ORDER BY user_name, user_id LIMIT 200
                    """
                )
                users = {
                    (row["user_id"], row["user_name"]) for row in await cursor.fetchall()
                }
            return {
                "departments": departments,
                "statuses": statuses,
                "users": [
                    {"id": user_id, "name": name}
                    for user_id, name in sorted(users, key=lambda item: (item[1], item[0]))
                ],
            }
        return {
            "departments": sorted({item["department"] for item in items if item["department"]}),
            "statuses": sorted({item["result_status"] for item in items if item["result_status"]}),
            "users": [
                {"id": user_id, "name": name}
                for user_id, name in sorted(users, key=lambda item: (item[1], item[0]))
            ],
        }


async def safe_record_audit(
    store: ToolAuditStore,
    **fields: Any,
) -> dict[str, Any] | None:
    """写审计失败只记服务日志，绝不影响工具执行、确认或业务写入。"""
    try:
        return await store.record(**fields)
    except Exception:
        logger.warning(
            "工具审计写入失败：tool=%s run_id=%s action=%s",
            fields.get("tool_name", ""),
            fields.get("run_id", ""),
            fields.get("action", ""),
            exc_info=True,
        )
        return None


# 模块级审计仓库由应用生命周期注入，无数据库测试默认使用内存实现。
_audit_store: ToolAuditStore = ToolAuditStore()


def configure_audit_store(store: ToolAuditStore) -> None:
    """应用启动时配置共享审计仓库。"""
    global _audit_store
    _audit_store = store


def get_audit_store() -> ToolAuditStore:
    """供运行时与路由读取当前审计仓库。"""
    return _audit_store
