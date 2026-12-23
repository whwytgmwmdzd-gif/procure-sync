"""A2A 任务持久化：任务快照跨请求可查，状态与产物事件按序留痕。"""

import asyncio
import logging
from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.a2a.protocol import TASK_STATES, TERMINAL_STATES, now_iso

logger = logging.getLogger(__name__)


def _iso(value: Any) -> str:
    """把数据库时间与内存时间统一成 ISO 字符串。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _record(row: dict[str, Any]) -> dict[str, Any]:
    """统一数据库行与内存记录的内部字段，路由只读取这一层。"""
    return {
        "id": str(row["id"]),
        "context_id": str(row["context_id"]),
        "user_id": str(row.get("user_id") or ""),
        "user_name": str(row.get("user_name") or ""),
        "role": str(row.get("role") or ""),
        "department": str(row.get("department") or ""),
        "skill_id": str(row.get("skill_id") or ""),
        "state": str(row.get("state") or "submitted"),
        "status_message": row.get("status_message"),
        "history": list(row.get("history") or []),
        "artifacts": list(row.get("artifacts") or []),
        "metadata": dict(row.get("metadata") or {}),
        "error": row.get("error"),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "finished_at": _iso(row.get("finished_at")),
    }


def public_task(record: dict[str, Any], history_length: int | None = None) -> dict[str, Any]:
    """把内部记录转换成 A2A Task，按需裁剪历史但不裁剪产物。"""
    history = record["history"]
    if isinstance(history_length, int) and history_length >= 0:
        history = history[-history_length:] if history_length else []
    status: dict[str, Any] = {
        "state": record["state"],
        "timestamp": record["updated_at"] or record["created_at"] or now_iso(),
    }
    if record.get("status_message"):
        status["message"] = record["status_message"]
    metadata = dict(record["metadata"])
    if record.get("error"):
        # A2A Task 没有顶层 error 字段，错误详情放入扩展 metadata 便于排障。
        metadata["error"] = record["error"]
    return {
        "kind": "task",
        "id": record["id"],
        "contextId": record["context_id"],
        "status": status,
        "history": history,
        "artifacts": record["artifacts"],
        "metadata": metadata,
    }


class A2ATaskStore:
    """生产写 ai.a2a_tasks，单测与无数据库场景使用等价的进程内快照。"""

    def __init__(self, pool: AsyncConnectionPool | None = None):
        """连接池为空时使用内存记录，离线测试无需启动 PostgreSQL。"""
        self.pool = pool
        self._tasks: dict[str, dict[str, Any]] = {}
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._seq = 0
        self._lock = asyncio.Lock()

    async def create(
        self,
        *,
        task_id: str,
        context_id: str,
        user: dict[str, Any],
        skill_id: str,
        message: dict[str, Any],
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        """登记新任务并保存首条用户消息；调用方已校验 UUID 与鉴权。"""
        user_id = str(user.get("id") or "")
        values = {
            "id": task_id,
            "context_id": context_id,
            "user_id": user_id,
            "user_name": str(user.get("displayName") or user.get("name") or ""),
            "role": str(user.get("role") or ""),
            "department": str(user.get("department") or ""),
            "skill_id": skill_id,
            "state": "submitted",
            "status_message": None,
            "history": [message],
            "artifacts": [],
            "metadata": metadata,
            "error": None,
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "finished_at": "",
        }
        if self.pool is None:
            async with self._lock:
                self._tasks[task_id] = values
            return _record(values)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO ai.a2a_tasks
                    (id, context_id, user_id, user_name, role, department,
                     skill_id, state, history, artifacts, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'submitted', %s, %s, %s)
                RETURNING *
                """,
                (
                    task_id,
                    context_id,
                    values["user_id"],
                    values["user_name"],
                    values["role"],
                    values["department"],
                    skill_id,
                    Jsonb([message]),
                    Jsonb([]),
                    Jsonb(metadata),
                ),
            )
            row = await cursor.fetchone()
        return _record(row or values)

    async def get(self, task_id: str) -> dict[str, Any] | None:
        """按任务号读取完整快照，未知任务返回空值由路由生成规范错误。"""
        if self.pool is None:
            async with self._lock:
                row = self._tasks.get(task_id)
                return _record(row) if row else None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM ai.a2a_tasks WHERE id = %s",
                (task_id,),
            )
            row = await cursor.fetchone()
        return _record(row) if row else None

    async def append_user_message(
        self,
        task_id: str,
        message: dict[str, Any],
    ) -> dict[str, Any] | None:
        """向未结束任务追加用户消息并回到 submitted，终态任务拒绝修改。"""
        if self.pool is None:
            async with self._lock:
                row = self._tasks.get(task_id)
                if not row or row["state"] in TERMINAL_STATES:
                    return None
                row["history"] = [*row["history"], message]
                row["state"] = "submitted"
                row["status_message"] = None
                row["error"] = None
                row["finished_at"] = ""
                row["updated_at"] = now_iso()
                return _record(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.a2a_tasks
                SET history = history || %s::jsonb,
                    state = 'submitted',
                    status_message = NULL,
                    error = NULL,
                    finished_at = NULL,
                    updated_at = now()
                WHERE id = %s AND state <> ALL(%s)
                RETURNING *
                """,
                (Jsonb([message]), task_id, list(TERMINAL_STATES)),
            )
            row = await cursor.fetchone()
        return _record(row) if row else None

    async def set_state(
        self,
        task_id: str,
        state: str,
        *,
        message: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        final: bool = False,
    ) -> dict[str, Any] | None:
        """更新任务状态；已进入终态的任务不会被迟到的完成事件覆盖。"""
        if state not in TASK_STATES:
            raise ValueError(f"未知 A2A 任务状态：{state}")
        if self.pool is None:
            async with self._lock:
                row = self._tasks.get(task_id)
                if not row or row["state"] in TERMINAL_STATES:
                    return _record(row) if row else None
                row["state"] = state
                row["status_message"] = message
                row["error"] = error
                row["updated_at"] = now_iso()
                if final:
                    row["finished_at"] = row["updated_at"]
                return _record(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.a2a_tasks
                SET state = %s,
                    status_message = %s,
                    error = %s,
                    updated_at = now(),
                    finished_at = CASE WHEN %s THEN now() ELSE finished_at END
                WHERE id = %s AND state <> ALL(%s)
                RETURNING *
                """,
                (
                    state,
                    Jsonb(message) if message is not None else None,
                    Jsonb(error) if error is not None else None,
                    final,
                    task_id,
                    list(TERMINAL_STATES),
                ),
            )
            row = await cursor.fetchone()
        return _record(row) if row else await self.get(task_id)

    async def add_artifact(
        self,
        task_id: str,
        artifact: dict[str, Any],
    ) -> dict[str, Any] | None:
        """追加一个已完成产物，保持任务原有状态不变。"""
        if self.pool is None:
            async with self._lock:
                row = self._tasks.get(task_id)
                if not row:
                    return None
                row["artifacts"] = [*row["artifacts"], artifact]
                row["updated_at"] = now_iso()
                return _record(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.a2a_tasks
                SET artifacts = artifacts || %s::jsonb,
                    updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (Jsonb([artifact]), task_id),
            )
            row = await cursor.fetchone()
        return _record(row) if row else None

    async def append_message(
        self,
        task_id: str,
        message: dict[str, Any],
    ) -> dict[str, Any] | None:
        """只追加消息、不改变任务状态，用于记录 Agent 的中途状态说明。"""
        if self.pool is None:
            async with self._lock:
                row = self._tasks.get(task_id)
                if not row:
                    return None
                row["history"] = [*row["history"], message]
                row["updated_at"] = now_iso()
                return _record(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.a2a_tasks
                SET history = history || %s::jsonb,
                    updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (Jsonb([message]), task_id),
            )
            row = await cursor.fetchone()
        return _record(row) if row else None

    async def cancel(
        self,
        task_id: str,
        message: dict[str, Any],
    ) -> tuple[str, dict[str, Any] | None]:
        """原子取消未结束任务，返回 ok / terminal / missing 供路由映射错误码。"""
        if self.pool is None:
            async with self._lock:
                row = self._tasks.get(task_id)
                if not row:
                    return "missing", None
                if row["state"] in TERMINAL_STATES:
                    return "terminal", _record(row)
                row["state"] = "canceled"
                row["status_message"] = message
                row["updated_at"] = now_iso()
                row["finished_at"] = row["updated_at"]
                return "ok", _record(row)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE ai.a2a_tasks
                SET state = 'canceled',
                    status_message = %s,
                    updated_at = now(),
                    finished_at = now()
                WHERE id = %s AND state <> ALL(%s)
                RETURNING *
                """,
                (Jsonb(message), task_id, list(TERMINAL_STATES)),
            )
            row = await cursor.fetchone()
        if row:
            return "ok", _record(row)
        existing = await self.get(task_id)
        return ("terminal" if existing else "missing"), existing

    async def add_event(
        self,
        task_id: str,
        event_kind: str,
        payload: dict[str, Any],
    ) -> int:
        """持久化状态或产物事件并返回序号，重新订阅时按序号去重。"""
        if self.pool is None:
            async with self._lock:
                self._seq += 1
                self._events.setdefault(task_id, []).append(
                    {"seq": self._seq, "kind": event_kind, "payload": payload}
                )
                return self._seq
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO ai.a2a_task_events (id, task_id, event_kind, payload)
                VALUES (%s, %s, %s, %s)
                RETURNING seq
                """,
                (str(uuid4()), task_id, event_kind, Jsonb(payload)),
            )
            row = await cursor.fetchone()
        return int(row["seq"]) if row else 0

    async def list_events(
        self,
        task_id: str,
        after_seq: int = 0,
    ) -> list[dict[str, Any]]:
        """按发生顺序返回事件，供 tasks/resubscribe 在订阅建立后补发。"""
        if self.pool is None:
            async with self._lock:
                return [
                    dict(item)
                    for item in self._events.get(task_id, [])
                    if int(item["seq"]) > after_seq
                ]
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT seq, event_kind, payload
                FROM ai.a2a_task_events
                WHERE task_id = %s AND seq > %s
                ORDER BY seq
                """,
                (task_id, after_seq),
            )
            rows = await cursor.fetchall()
        return [
            {"seq": int(row["seq"]), "kind": row["event_kind"], "payload": row["payload"]}
            for row in rows
        ]
