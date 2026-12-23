"""用户长期语义记忆：按用户隔离、可关闭、可删除，并复用现有 embedding 配置。"""

from __future__ import annotations

import hashlib
import math
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg_pool import AsyncConnectionPool

from app.services.documents import vector_literal
from app.services.embedding import EmbeddingProvider

# 记忆类型固定为白名单，避免自由标签让检索和管理口径漂移。
MEMORY_KINDS: dict[str, str] = {
    "preference": "偏好",
    "supplier_fact": "供应商事实",
    "profile": "用户画像",
    "topic": "常问主题",
}

# 明显凭据与个人信息不进入长期记忆，防止用户一句“记住”把密钥写入向量库。
SENSITIVE_PATTERN = re.compile(
    r"(?i)(api[\s_-]*key|access[\s_-]*token|secret|password|passwd|私钥|密钥|密码|令牌|"
    r"身份证|银行卡|信用卡|cvv|手机号)"
)


def _now() -> datetime:
    """统一使用带时区的 UTC 时间，保证数据库与内存实现一致。"""
    return datetime.now(UTC)


def normalize_kind(kind: str) -> str:
    """校验记忆类型；未知类型直接拒绝，避免把长期记忆做成任意分类。"""
    value = str(kind or "").strip()
    if value not in MEMORY_KINDS:
        allowed = "、".join(MEMORY_KINDS)
        raise ValueError(f"记忆类型只能取：{allowed}")
    return value


def normalize_content(content: str, max_chars: int = 500) -> str:
    """压缩空白并拒绝空内容、超长内容及明显敏感信息。"""
    value = re.sub(r"\s+", " ", str(content or "")).strip()
    if len(value) < 2:
        raise ValueError("记忆内容至少需要 2 个字符")
    if len(value) > max_chars:
        raise ValueError(f"记忆内容不能超过 {max_chars} 个字符")
    if SENSITIVE_PATTERN.search(value):
        raise ValueError("检测到密钥、密码或个人敏感信息，未写入长期记忆")
    return value


def _content_hash(kind: str, content: str) -> str:
    """按类型与规范化正文生成去重指纹，大小写和空白差异不会重复入库。"""
    payload = f"{kind}\n{content.casefold()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _public(row: dict[str, Any]) -> dict[str, Any]:
    """把数据库行转换为前端稳定结构，不返回向量和用户凭据。"""
    kind = str(row.get("kind") or "preference")
    return {
        "id": str(row.get("id") or ""),
        "kind": kind,
        "kind_label": MEMORY_KINDS.get(kind, kind),
        "content": str(row.get("content") or ""),
        "source": str(row.get("source") or "manual"),
        "enabled": bool(row.get("enabled", True)),
        "thread_id": str(row.get("thread_id") or ""),
        "run_id": str(row.get("run_id") or ""),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _cosine(left: list[float], right: list[float]) -> float:
    """内存测试实现使用余弦相似度，与 pgvector cosine distance 口径一致。"""
    numerator = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return numerator / (left_norm * right_norm)


class MemoryStore:
    """长期记忆仓储；有连接池时落 ai schema，无连接池时提供测试用内存实现。"""

    def __init__(
        self,
        pool: AsyncConnectionPool | None = None,
        *,
        max_content_chars: int = 500,
        max_items: int = 200,
    ):
        """保存共享连接池及内容边界，内存实现仅供离线测试与降级。"""
        self.pool = pool
        self.max_content_chars = max_content_chars
        self.max_items = max_items
        # 键为用户 ID，值以记忆 ID 为键，模拟数据库的强隔离。
        self._items: dict[str, dict[str, dict[str, Any]]] = {}
        # 每个用户默认开启记忆；显式关闭后保留已有内容。
        self._enabled: dict[str, bool] = {}

    async def get_settings(self, user_id: str) -> dict[str, Any]:
        """返回当前用户开关；没有记录时默认开启，方便新用户直接使用。"""
        owner = self._owner(user_id)
        if self.pool is None:
            return {"enabled": self._enabled.get(owner, True)}
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT enabled FROM ai.memory_settings WHERE user_id = %s",
                (owner,),
            )
            row = await cursor.fetchone()
        return {"enabled": bool(row["enabled"]) if row else True}

    async def set_enabled(self, user_id: str, enabled: bool) -> dict[str, Any]:
        """更新用户开关；关闭只停止注入和自动写入，不删除已有记忆。"""
        owner = self._owner(user_id)
        if self.pool is None:
            self._enabled[owner] = bool(enabled)
            return {"enabled": bool(enabled)}
        async with self.pool.connection() as connection:
            await connection.execute(
                """
                INSERT INTO ai.memory_settings (user_id, enabled, updated_at)
                VALUES (%s, %s, now())
                ON CONFLICT (user_id) DO UPDATE
                SET enabled = EXCLUDED.enabled, updated_at = now()
                """,
                (owner, bool(enabled)),
            )
        return {"enabled": bool(enabled)}

    async def list(
        self,
        user_id: str,
        *,
        kind: str = "",
        keyword: str = "",
    ) -> list[dict[str, Any]]:
        """按用户列出记忆，可追加类型和正文关键字过滤。"""
        owner = self._owner(user_id)
        resolved_kind = normalize_kind(kind) if kind else ""
        text = str(keyword or "").strip().casefold()
        if self.pool is None:
            rows = [
                item
                for item in self._items.get(owner, {}).values()
                if (not resolved_kind or item["kind"] == resolved_kind)
                and (not text or text in item["content"].casefold())
            ]
            return [
                _public(row)
                for row in sorted(rows, key=lambda item: item["updated_at"], reverse=True)
            ]
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, kind, content, source, enabled, thread_id, run_id,
                       created_at, updated_at
                FROM ai.user_memories
                WHERE user_id = %s
                  AND (%s = '' OR kind = %s)
                  AND (%s = '' OR content ILIKE %s)
                ORDER BY updated_at DESC, created_at DESC
                LIMIT %s
                """,
                (owner, resolved_kind, resolved_kind, text, f"%{text}%", self.max_items),
            )
            rows = await cursor.fetchall()
        return [_public(row) for row in rows]

    async def create(
        self,
        user_id: str,
        *,
        kind: str,
        content: str,
        provider: EmbeddingProvider,
        source: str = "manual",
        thread_id: str = "",
        run_id: str = "",
        automatic: bool = False,
    ) -> dict[str, Any]:
        """新增或按重复内容更新记忆；自动写入必须尊重用户关闭开关。"""
        owner = self._owner(user_id)
        if automatic and not (await self.get_settings(owner))["enabled"]:
            raise PermissionError("用户已关闭长期记忆，自动写入被拒绝")
        resolved_kind = normalize_kind(kind)
        value = normalize_content(content, self.max_content_chars)
        digest = _content_hash(resolved_kind, value)
        vector = (await provider.embed([value]))[0]
        if self.pool is None:
            user_items = self._items.setdefault(owner, {})
            existing = next(
                (item for item in user_items.values() if item["content_hash"] == digest),
                None,
            )
            now = _now()
            if existing:
                existing.update(
                    {
                        "content": value,
                        "enabled": True,
                        "source": source or existing["source"],
                        "thread_id": thread_id or existing["thread_id"],
                        "run_id": run_id or existing["run_id"],
                        "embedding": vector,
                        "embedding_provider": provider.identity,
                        "updated_at": now,
                    }
                )
                return _public(existing)
            if len(user_items) >= self.max_items:
                raise ValueError("长期记忆数量已达上限，请先删除不再需要的内容")
            item = {
                "id": str(uuid4()),
                "user_id": owner,
                "kind": resolved_kind,
                "content": value,
                "content_hash": digest,
                "embedding": vector,
                "embedding_provider": provider.identity,
                "source": source or "manual",
                "enabled": True,
                "thread_id": thread_id,
                "run_id": run_id,
                "created_at": now,
                "updated_at": now,
            }
            user_items[item["id"]] = item
            return _public(item)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO ai.user_memories
                    (id, user_id, kind, content, content_hash, embedding,
                     embedding_provider, source, enabled, thread_id, run_id)
                VALUES (%s, %s, %s, %s, %s, %s::public.vector, %s, %s, true, %s, %s)
                ON CONFLICT (user_id, kind, content_hash) DO UPDATE
                SET content = EXCLUDED.content,
                    embedding = EXCLUDED.embedding,
                    embedding_provider = EXCLUDED.embedding_provider,
                    source = EXCLUDED.source,
                    enabled = true,
                    thread_id = EXCLUDED.thread_id,
                    run_id = EXCLUDED.run_id,
                    updated_at = now()
                RETURNING id, kind, content, source, enabled, thread_id, run_id,
                          created_at, updated_at
                """,
                (
                    uuid4(),
                    owner,
                    resolved_kind,
                    value,
                    digest,
                    vector_literal(vector),
                    provider.identity,
                    source or "manual",
                    thread_id,
                    run_id,
                ),
            )
            row = await cursor.fetchone()
        return _public(row)

    async def update(
        self,
        user_id: str,
        memory_id: str,
        *,
        kind: str | None,
        content: str | None,
        provider: EmbeddingProvider,
    ) -> dict[str, Any] | None:
        """编辑自己的记忆，正文变化时重新生成向量并检查重复。"""
        owner = self._owner(user_id)
        try:
            identifier = UUID(memory_id)
        except (TypeError, ValueError):
            return None
        if self.pool is None:
            item = self._items.get(owner, {}).get(str(identifier))
            if not item:
                return None
            next_kind = normalize_kind(kind) if kind else item["kind"]
            next_content = (
                normalize_content(content, self.max_content_chars)
                if content is not None
                else item["content"]
            )
            digest = _content_hash(next_kind, next_content)
            duplicate = next(
                (
                    other
                    for other in self._items.get(owner, {}).values()
                    if other["id"] != item["id"] and other["content_hash"] == digest
                ),
                None,
            )
            if duplicate:
                raise ValueError("相同内容的记忆已存在")
            item.update(
                {
                    "kind": next_kind,
                    "content": next_content,
                    "content_hash": digest,
                    "embedding": (await provider.embed([next_content]))[0],
                    "updated_at": _now(),
                }
            )
            return _public(item)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, kind, content FROM ai.user_memories
                WHERE id = %s AND user_id = %s
                """,
                (identifier, owner),
            )
            current = await cursor.fetchone()
            if not current:
                return None
            next_kind = normalize_kind(kind) if kind else str(current["kind"])
            next_content = (
                normalize_content(content, self.max_content_chars)
                if content is not None
                else str(current["content"])
            )
            digest = _content_hash(next_kind, next_content)
            duplicate = await connection.execute(
                """
                SELECT id FROM ai.user_memories
                WHERE user_id = %s AND kind = %s AND content_hash = %s AND id <> %s
                """,
                (owner, next_kind, digest, identifier),
            )
            if await duplicate.fetchone():
                raise ValueError("相同内容的记忆已存在")
            vector = (await provider.embed([next_content]))[0]
            cursor = await connection.execute(
                """
                UPDATE ai.user_memories
                SET kind = %s, content = %s, content_hash = %s,
                    embedding = %s::public.vector, embedding_provider = %s,
                    updated_at = now()
                WHERE id = %s AND user_id = %s
                RETURNING id, kind, content, source, enabled, thread_id, run_id,
                          created_at, updated_at
                """,
                (
                    next_kind,
                    next_content,
                    digest,
                    vector_literal(vector),
                    provider.identity,
                    identifier,
                    owner,
                ),
            )
            row = await cursor.fetchone()
        return _public(row) if row else None

    async def delete(self, user_id: str, memory_id: str) -> bool:
        """按 ID 删除当前用户的一条记忆，其他账号的 ID 一律视为不存在。"""
        owner = self._owner(user_id)
        try:
            identifier = UUID(memory_id)
        except (TypeError, ValueError):
            return False
        if self.pool is None:
            return self._items.get(owner, {}).pop(str(identifier), None) is not None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "DELETE FROM ai.user_memories WHERE id = %s AND user_id = %s RETURNING id",
                (identifier, owner),
            )
            row = await cursor.fetchone()
        return bool(row)

    async def clear(self, user_id: str, keyword: str = "") -> int:
        """按关键字删除或清空当前用户全部记忆，返回删除条数。"""
        owner = self._owner(user_id)
        text = str(keyword or "").strip()
        if self.pool is None:
            user_items = self._items.get(owner, {})
            ids = [
                key
                for key, item in user_items.items()
                if not text or text.casefold() in item["content"].casefold()
            ]
            for key in ids:
                user_items.pop(key, None)
            return len(ids)
        async with self.pool.connection() as connection:
            if text:
                cursor = await connection.execute(
                    """
                    DELETE FROM ai.user_memories
                    WHERE user_id = %s AND content ILIKE %s
                    RETURNING id
                    """,
                    (owner, f"%{text}%"),
                )
            else:
                cursor = await connection.execute(
                    "DELETE FROM ai.user_memories WHERE user_id = %s RETURNING id",
                    (owner,),
                )
            rows = await cursor.fetchall()
        return len(rows)

    async def search(
        self,
        user_id: str,
        query: str,
        provider: EmbeddingProvider,
        *,
        top_k: int,
        min_similarity: float,
    ) -> list[dict[str, Any]]:
        """在用户自己的启用记忆中做向量检索；关闭开关时立即返回空列表。"""
        owner = self._owner(user_id)
        if not query.strip() or not (await self.get_settings(owner))["enabled"]:
            return []
        vector = (await provider.embed([query]))[0]
        if self.pool is None:
            candidates: list[tuple[float, dict[str, Any]]] = []
            for item in self._items.get(owner, {}).values():
                if not item["enabled"]:
                    continue
                if item.get("embedding_provider") != provider.identity:
                    continue
                similarity = _cosine(vector, item["embedding"])
                if similarity >= min_similarity:
                    candidates.append((similarity, item))
            candidates.sort(key=lambda pair: pair[0], reverse=True)
            return [
                {**_public(item), "similarity": round(similarity, 4)}
                for similarity, item in candidates[:top_k]
            ]
        literal = vector_literal(vector)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT m.id, m.kind, m.content, m.source, m.enabled,
                       m.thread_id, m.run_id, m.created_at, m.updated_at,
                       1 - (m.embedding <=> %s::public.vector) AS similarity
                FROM ai.user_memories m
                LEFT JOIN ai.memory_settings s ON s.user_id = m.user_id
                WHERE m.user_id = %s
                  AND m.enabled = true
                  AND COALESCE(s.enabled, true) = true
                  AND m.embedding_provider = %s
                  AND 1 - (m.embedding <=> %s::public.vector) >= %s
                ORDER BY m.embedding <=> %s::public.vector
                LIMIT %s
                """,
                (
                    literal,
                    owner,
                    provider.identity,
                    literal,
                    min_similarity,
                    literal,
                    top_k,
                ),
            )
            rows = await cursor.fetchall()
        return [
            {
                **_public(row),
                "similarity": round(float(row.get("similarity") or 0), 4),
            }
            for row in rows
        ]

    def _owner(self, user_id: str) -> str:
        """拒绝空用户标识，所有 CRUD 与检索都必须绑定登录账号。"""
        owner = str(user_id or "").strip()
        if not owner:
            raise ValueError("长期记忆必须绑定登录用户")
        return owner
