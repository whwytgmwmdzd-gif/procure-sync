"""转人工记录：保存排队、人工回复与恢复状态，上下文仍由 LangGraph 检查点持有。"""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

# 对外状态固定为三段，前端和管理接口不需要理解内部恢复细节。
HANDOFF_STATUSES: dict[str, str] = {
    "waiting_human": "等待人工",
    "resumed": "正在恢复",
    "closed": "已处理",
}

# 触发原因使用稳定编码，前端可翻译且便于统计。
HANDOFF_REASONS: dict[str, str] = {
    "user_request": "用户主动转人工",
    "complaint": "投诉或强烈不满",
    "unresolved": "Agent 无法继续处理",
    "tool_issue": "工具或业务数据异常",
    "other": "其他原因",
}


def _now() -> datetime:
    """统一生成带时区的处理时间。"""
    return datetime.now(UTC)


def normalize_reason(reason: str) -> str:
    """校验转人工原因，未知编码回退为其他，避免队列筛选失真。"""
    value = str(reason or "").strip()
    return value if value in HANDOFF_REASONS else "other"


def _public(row: dict[str, Any]) -> dict[str, Any]:
    """把数据库行转换为 API 结构，不返回授权凭据或完整检查点状态。"""
    status = str(row.get("status") or "waiting_human")
    reason = str(row.get("reason") or "other")
    return {
        "id": str(row.get("id") or ""),
        "thread_id": str(row.get("thread_id") or ""),
        "run_id": str(row.get("run_id") or ""),
        "conversation_id": str(row.get("conversation_id") or ""),
        "user_id": str(row.get("user_id") or ""),
        "user_name": str(row.get("user_name") or ""),
        "user_role": str(row.get("user_role") or ""),
        "department": str(row.get("department") or ""),
        "reason": reason,
        "reason_label": HANDOFF_REASONS.get(reason, reason),
        "summary": str(row.get("summary") or ""),
        "status": status,
        "status_label": HANDOFF_STATUSES.get(status, status),
        "assigned_id": str(row.get("assigned_id") or ""),
        "assigned_name": str(row.get("assigned_name") or ""),
        "reply": str(row.get("reply") or ""),
        "context": row.get("context") or {},
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "resumed_at": row.get("resumed_at"),
        "closed_at": row.get("closed_at"),
    }


class HandoffStore:
    """转人工仓储；无连接池时使用内存数据，保证图节点与单测可独立运行。"""

    def __init__(self, pool: AsyncConnectionPool | None = None, *, max_items: int = 500):
        """保存连接池与内存上限，内存实现只用于测试或数据库不可用时的明确失败。"""
        self.pool = pool
        self.max_items = max_items
        # 内存记录以 ID 为键，按创建时间倒序返回。
        self._items: dict[str, dict[str, Any]] = {}

    async def create(
        self,
        *,
        handoff_id: str,
        thread_id: str,
        run_id: str,
        conversation_id: str,
        user_id: str,
        user_name: str,
        user_role: str,
        department: str,
        reason: str,
        summary: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """创建等待人工记录；同一线程已有等待记录时直接复用，避免重复排队。"""
        owner = str(user_id or "").strip()
        if not owner or not thread_id:
            raise ValueError("转人工必须绑定登录用户与会话线程")
        normalized_reason = normalize_reason(reason)
        text = str(summary or "").strip()[:1000]
        existing = await self.find_waiting_by_thread(thread_id)
        if existing:
            return existing
        if self.pool is None:
            if len(self._items) >= self.max_items:
                raise ValueError("转人工队列已达上限")
            now = _now()
            row = {
                "id": str(UUID(handoff_id)),
                "thread_id": thread_id,
                "run_id": run_id,
                "conversation_id": conversation_id,
                "user_id": owner,
                "user_name": user_name,
                "user_role": user_role,
                "department": department,
                "reason": normalized_reason,
                "summary": text,
                "status": "waiting_human",
                "assigned_id": "",
                "assigned_name": "",
                "reply": "",
                "context": context or {},
                "created_at": now,
                "updated_at": now,
                "resumed_at": None,
                "closed_at": None,
            }
            self._items[row["id"]] = row
            return _public(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO ai.handoffs
                    (id, thread_id, run_id, conversation_id, user_id, user_name,
                     user_role, department, reason, summary, status, context)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        'waiting_human', %s)
                RETURNING id, thread_id, run_id, conversation_id, user_id, user_name,
                          user_role, department, reason, summary, status, assigned_id,
                          assigned_name, reply, context, created_at, updated_at,
                          resumed_at, closed_at
                """,
                (
                    UUID(handoff_id),
                    thread_id,
                    run_id,
                    UUID(conversation_id) if conversation_id else None,
                    owner,
                    user_name,
                    user_role,
                    department,
                    normalized_reason,
                    text,
                    Jsonb(context or {}),
                ),
            )
            row = await cursor.fetchone()
        return _public(row)

    async def get(self, handoff_id: str) -> dict[str, Any] | None:
        """按 ID 读取记录；非法 UUID 视为不存在。"""
        try:
            identifier = UUID(handoff_id)
        except (TypeError, ValueError):
            return None
        if self.pool is None:
            row = self._items.get(str(identifier))
            return _public(row) if row else None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, thread_id, run_id, conversation_id, user_id, user_name,
                       user_role, department, reason, summary, status, assigned_id,
                       assigned_name, reply, context, created_at, updated_at,
                       resumed_at, closed_at
                FROM ai.handoffs WHERE id = %s
                """,
                (identifier,),
            )
            row = await cursor.fetchone()
        return _public(row) if row else None

    async def find_waiting_by_thread(self, thread_id: str) -> dict[str, Any] | None:
        """查找同一检查点线程尚在等待的记录，用于节点幂等。"""
        if self.pool is None:
            row = next(
                (
                    item
                    for item in self._items.values()
                    if item["thread_id"] == thread_id
                    and item["status"] == "waiting_human"
                ),
                None,
            )
            return _public(row) if row else None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, thread_id, run_id, conversation_id, user_id, user_name,
                       user_role, department, reason, summary, status, assigned_id,
                       assigned_name, reply, context, created_at, updated_at,
                       resumed_at, closed_at
                FROM ai.handoffs
                WHERE thread_id = %s AND status = 'waiting_human'
                ORDER BY created_at DESC LIMIT 1
                """,
                (thread_id,),
            )
            row = await cursor.fetchone()
        return _public(row) if row else None

    async def list_for_user(
        self,
        user_id: str,
        *,
        status: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """普通用户只能读取自己的记录。"""
        owner = str(user_id or "").strip()
        if not owner:
            return []
        resolved_status = status if status in HANDOFF_STATUSES else ""
        if self.pool is None:
            rows = [
                _public(row)
                for row in self._items.values()
                if row["user_id"] == owner
                and (not resolved_status or row["status"] == resolved_status)
            ]
        else:
            async with self.pool.connection() as connection:
                cursor = await connection.execute(
                    """
                    SELECT id, thread_id, run_id, conversation_id, user_id, user_name,
                           user_role, department, reason, summary, status, assigned_id,
                           assigned_name, reply, context, created_at, updated_at,
                           resumed_at, closed_at
                    FROM ai.handoffs
                    WHERE user_id = %s
                      AND (%s = '' OR status = %s)
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (owner, resolved_status, resolved_status, max(1, min(limit, 100))),
                )
                rows = [_public(row) for row in await cursor.fetchall()]
        return sorted(rows, key=lambda item: str(item["created_at"]), reverse=True)[
            : max(1, min(limit, 100))
        ]

    async def list_queue(
        self,
        *,
        status: str = "",
        department: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """人工处理队列按状态和部门筛选；空部门表示管理员跨部门查看。"""
        resolved_status = status if status in HANDOFF_STATUSES else ""
        if self.pool is None:
            rows = [
                _public(row)
                for row in self._items.values()
                if (not resolved_status or row["status"] == resolved_status)
                and (not department or row["department"] == department)
            ]
        else:
            async with self.pool.connection() as connection:
                cursor = await connection.execute(
                    """
                    SELECT id, thread_id, run_id, conversation_id, user_id, user_name,
                           user_role, department, reason, summary, status, assigned_id,
                           assigned_name, reply, context, created_at, updated_at,
                           resumed_at, closed_at
                    FROM ai.handoffs
                    WHERE (%s = '' OR status = %s)
                      AND (%s = '' OR department = %s)
                    ORDER BY
                        CASE WHEN status = 'waiting_human' THEN 0 ELSE 1 END,
                        created_at DESC
                    LIMIT %s
                    """,
                    (
                        resolved_status,
                        resolved_status,
                        department,
                        department,
                        max(1, min(limit, 100)),
                    ),
                )
                rows = [_public(row) for row in await cursor.fetchall()]
        return rows

    async def claim(
        self,
        handoff_id: str,
        *,
        assigned_id: str,
        assigned_name: str,
        reply: str,
    ) -> dict[str, Any] | None:
        """原子领取等待记录并转为 resumed；只有一个处理人能成功。"""
        try:
            identifier = UUID(handoff_id)
        except (TypeError, ValueError):
            return None
        text = str(reply or "").strip()
        if not text:
            return None
        if self.pool is None:
            row = self._items.get(str(identifier))
            if not row or row["status"] != "waiting_human":
                return None
            row.update(
                {
                    "status": "resumed",
                    "assigned_id": assigned_id,
                    "assigned_name": assigned_name,
                    "reply": text,
                    "resumed_at": _now(),
                    "updated_at": _now(),
                }
            )
            return _public(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.handoffs
                SET status = 'resumed', assigned_id = %s, assigned_name = %s,
                    reply = %s, resumed_at = now(), updated_at = now()
                WHERE id = %s AND status = 'waiting_human'
                RETURNING id, thread_id, run_id, conversation_id, user_id, user_name,
                          user_role, department, reason, summary, status, assigned_id,
                          assigned_name, reply, context, created_at, updated_at,
                          resumed_at, closed_at
                """,
                (assigned_id, assigned_name, text, identifier),
            )
            row = await cursor.fetchone()
        return _public(row) if row else None

    async def close(self, handoff_id: str, *, reply: str = "") -> dict[str, Any] | None:
        """把已恢复的记录置为 closed，保留回复和处理人。"""
        try:
            identifier = UUID(handoff_id)
        except (TypeError, ValueError):
            return None
        if self.pool is None:
            row = self._items.get(str(identifier))
            if not row:
                return None
            row.update(
                {
                    "status": "closed",
                    "reply": str(reply or row.get("reply") or ""),
                    "closed_at": _now(),
                    "updated_at": _now(),
                }
            )
            return _public(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.handoffs
                SET status = 'closed',
                    reply = CASE WHEN %s = '' THEN reply ELSE %s END,
                    closed_at = now(), updated_at = now()
                WHERE id = %s
                RETURNING id, thread_id, run_id, conversation_id, user_id, user_name,
                          user_role, department, reason, summary, status, assigned_id,
                          assigned_name, reply, context, created_at, updated_at,
                          resumed_at, closed_at
                """,
                (str(reply or ""), str(reply or ""), identifier),
            )
            row = await cursor.fetchone()
        return _public(row) if row else None

    async def reset_waiting(self, handoff_id: str) -> dict[str, Any] | None:
        """恢复失败时退回 waiting_human，允许人工修改回复后重试。"""
        try:
            identifier = UUID(handoff_id)
        except (TypeError, ValueError):
            return None
        if self.pool is None:
            row = self._items.get(str(identifier))
            if not row:
                return None
            row.update(
                {
                    "status": "waiting_human",
                    "assigned_id": "",
                    "assigned_name": "",
                    "reply": "",
                    "resumed_at": None,
                    "updated_at": _now(),
                }
            )
            return _public(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.handoffs
                SET status = 'waiting_human', assigned_id = '', assigned_name = '',
                    reply = '', resumed_at = NULL, updated_at = now()
                WHERE id = %s AND status = 'resumed'
                RETURNING id, thread_id, run_id, conversation_id, user_id, user_name,
                          user_role, department, reason, summary, status, assigned_id,
                          assigned_name, reply, context, created_at, updated_at,
                          resumed_at, closed_at
                """,
                (identifier,),
            )
            row = await cursor.fetchone()
        return _public(row) if row else None
