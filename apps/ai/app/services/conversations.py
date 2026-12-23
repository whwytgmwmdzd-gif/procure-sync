"""按登录用户持久化 AI 会话和消息，供前端恢复历史与继续同一上下文。"""

import re
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool


def _title_from_message(content: str) -> str:
    """把首条用户消息压缩成会话标题，避免换行和过长文本撑破列表。"""
    normalized = re.sub(r"\s+", " ", content or "").strip()
    return (normalized[:40] or "新对话")


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    """统一会话摘要的公开字段，不向前端暴露内部 meta。"""
    return {
        "id": str(row["id"]),
        "title": str(row.get("title") or "新对话"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "message_count": int(row.get("message_count") or 0),
    }


def _message(row: dict[str, Any]) -> dict[str, Any]:
    """把数据库消息转换成前端可直接渲染的稳定结构。"""
    return {
        "id": str(row["id"]),
        "role": str(row["role"]),
        "content": str(row["content"] or ""),
        "meta": row.get("meta") or {},
        "created_at": row["created_at"],
    }


class ConversationStore:
    """会话仓储只访问 ai schema，并通过 user_id 强制隔离不同登录账号。"""

    def __init__(self, pool: AsyncConnectionPool):
        """复用应用连接池，避免每次聊天重新建立数据库连接。"""
        self.pool = pool

    async def ensure(
        self,
        user_id: str,
        requested_id: str | None,
        first_message: str,
    ) -> dict[str, Any]:
        """创建新会话或继续当前用户已有会话，拒绝复用其他账号的 UUID。"""
        owner = user_id.strip()
        if not owner:
            raise ValueError("持久化会话必须绑定登录用户")

        requested_uuid: UUID | None = None
        if requested_id:
            try:
                requested_uuid = UUID(requested_id)
            except (TypeError, ValueError):
                requested_uuid = None

        async with self.pool.connection() as connection:
            if requested_uuid is not None:
                cursor = await connection.execute(
                    """
                    SELECT id, title, created_at, updated_at
                    FROM ai.sessions
                    WHERE id = %s AND user_id = %s
                    """,
                    (requested_uuid, owner),
                )
                existing = await cursor.fetchone()
                if existing:
                    cursor = await connection.execute(
                        """
                        UPDATE ai.sessions
                        SET title = CASE
                                WHEN title = '新对话' THEN %s
                                ELSE title
                            END,
                            updated_at = now()
                        WHERE id = %s
                        RETURNING id, title, created_at, updated_at
                        """,
                        (_title_from_message(first_message), existing["id"]),
                    )
                    row = await cursor.fetchone()
                    return {**_summary(row), "message_count": 0}

            session_id = uuid4()
            cursor = await connection.execute(
                """
                INSERT INTO ai.sessions (id, user_id, title)
                VALUES (%s, %s, %s)
                RETURNING id, title, created_at, updated_at
                """,
                (session_id, owner, _title_from_message(first_message)),
            )
            row = await cursor.fetchone()
        return {**_summary(row), "message_count": 0}

    async def append_message(
        self,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
        meta: dict[str, Any] | None = None,
    ) -> str:
        """追加会话消息并返回消息 UUID；连续重试时复用已保存的同条用户问题。"""
        if role not in {"system", "user", "assistant", "tool"}:
            raise ValueError("不支持的会话消息角色")
        try:
            session_uuid = UUID(conversation_id)
        except (TypeError, ValueError):
            return ""

        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, role, content
                FROM ai.messages
                WHERE session_id = %s
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (session_uuid,),
            )
            latest = await cursor.fetchone()
            if role == "user" and latest and latest["role"] == "user":
                if str(latest["content"]) == content:
                    return str(latest["id"])

            cursor = await connection.execute(
                """
                INSERT INTO ai.messages (id, session_id, role, content, meta)
                SELECT %s, id, %s, %s, %s
                FROM ai.sessions
                WHERE id = %s AND user_id = %s
                RETURNING id
                """,
                (
                    uuid4(),
                    role,
                    content,
                    Jsonb(meta or {}),
                    session_uuid,
                    user_id,
                ),
            )
            inserted = await cursor.fetchone()
            if not inserted:
                return ""
            await connection.execute(
                "UPDATE ai.sessions SET updated_at = now() WHERE id = %s",
                (session_uuid,),
            )
        return str(inserted["id"])

    async def list_for_user(
        self,
        user_id: str,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """按最近更新时间列出当前用户会话，不返回其他账号的数据。"""
        owner = user_id.strip()
        if not owner:
            return []
        safe_limit = max(1, min(limit, 50))
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT s.id, s.title, s.created_at, s.updated_at,
                       count(m.id)::integer AS message_count
                FROM ai.sessions s
                LEFT JOIN ai.messages m ON m.session_id = s.id
                WHERE s.user_id = %s
                GROUP BY s.id
                ORDER BY s.updated_at DESC, s.created_at DESC
                LIMIT %s
                """,
                (owner, safe_limit),
            )
            rows = await cursor.fetchall()
        return [_summary(row) for row in rows]

    async def get_for_user(
        self,
        user_id: str,
        conversation_id: str,
    ) -> dict[str, Any] | None:
        """读取当前用户会话及最近 100 条消息，旧消息仍保留在数据库。"""
        try:
            session_uuid = UUID(conversation_id)
        except (TypeError, ValueError):
            return None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, title, created_at, updated_at
                FROM ai.sessions
                WHERE id = %s AND user_id = %s
                """,
                (session_uuid, user_id),
            )
            session = await cursor.fetchone()
            if not session:
                return None
            cursor = await connection.execute(
                """
                SELECT id, role, content, meta, created_at
                FROM (
                    SELECT id, role, content, meta, created_at
                    FROM ai.messages
                    WHERE session_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT 100
                ) recent
                ORDER BY created_at ASC, id ASC
                """,
                (session_uuid,),
            )
            rows = await cursor.fetchall()
        return {
            "id": str(session["id"]),
            "title": str(session["title"]),
            "created_at": session["created_at"],
            "updated_at": session["updated_at"],
            "messages": [_message(row) for row in rows],
        }

    async def delete_for_user(self, user_id: str, conversation_id: str) -> bool:
        """删除当前用户会话；消息由外键级联清理。"""
        try:
            session_uuid = UUID(conversation_id)
        except (TypeError, ValueError):
            return False
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                DELETE FROM ai.sessions
                WHERE id = %s AND user_id = %s
                RETURNING id
                """,
                (session_uuid, user_id),
            )
            deleted = await cursor.fetchone()
        return bool(deleted)

    async def history_memory(self, user_id: str, conversation_id: str) -> dict[str, Any]:
        """读取会话内已压缩的历史摘要，找不到时返回空字典。"""
        try:
            session_uuid = UUID(conversation_id)
        except (TypeError, ValueError):
            return {}
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT COALESCE(meta->'history', '{}'::jsonb) AS history
                FROM ai.sessions
                WHERE id = %s AND user_id = %s
                """,
                (session_uuid, user_id),
            )
            row = await cursor.fetchone()
        if not row:
            return {}
        value = row["history"]
        return dict(value) if isinstance(value, dict) else {}

    async def save_history_memory(
        self,
        user_id: str,
        conversation_id: str,
        summary: str,
        covered: int,
        prefix_hash: str,
    ) -> None:
        """把滚动摘要写回会话 meta，供下一轮复用并避免重复调用模型压缩。"""
        try:
            session_uuid = UUID(conversation_id)
        except (TypeError, ValueError):
            return
        payload = {
            "summary": summary,
            "covered": max(0, int(covered)),
            "prefix_hash": prefix_hash,
        }
        async with self.pool.connection() as connection:
            await connection.execute(
                """
                UPDATE ai.sessions
                SET meta = jsonb_set(
                    COALESCE(meta, '{}'::jsonb),
                    '{history}',
                    %s,
                    true
                )
                WHERE id = %s AND user_id = %s
                """,
                (Jsonb(payload), session_uuid, user_id),
            )
