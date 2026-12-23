"""写入类工具的一次性确认凭证：优先落库，供多实例共享与原子消费。"""

import asyncio
import hashlib
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool


@dataclass
class PendingWrite:
    """等待用户确认的写操作，token 使用一次后立即失效。"""

    tool_name: str
    trace_id: str
    # 幂等键代表一次建单意图；重放同一意图时业务侧据此返回原单据。
    idempotency_key: str
    # 只保存登录凭据摘要，确认时重新计算并比对，避免明文令牌落库。
    authorization_hash: str
    payload: dict[str, Any]
    preview: dict[str, Any]
    expires_at: float
    # 暂停中的 LangGraph thread_id，用于确认后端恢复图执行。
    thread_id: str = ""


def _digest(value: str) -> str:
    """对令牌做 SHA-256 摘要，数据库泄露时也无法直接还原或重放。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _pending_from_row(row: dict[str, Any]) -> PendingWrite:
    """把确认表行还原为凭证对象，字段与内存实现保持一致。"""
    return PendingWrite(
        tool_name=row["tool_name"],
        trace_id=str(row["trace_id"]),
        idempotency_key=row.get("idempotency_key") or "",
        authorization_hash=row["authorization_hash"],
        payload=row["payload"],
        preview=row["preview"],
        expires_at=row["expires_at"].timestamp(),
        thread_id=row.get("thread_id") or "",
    )


class ConfirmationStore:
    """确认凭证仓库；注入连接池时写入 ai.confirmations，多实例共享。"""

    def __init__(self, ttl_seconds: int = 300, pool: AsyncConnectionPool | None = None):
        """连接池为空时退回内存实现，仅供单元测试与离线评估使用。"""
        # 凭证有效期由配置注入，过期后必须重新生成草案。
        self.ttl_seconds = ttl_seconds
        # 生产环境由应用生命周期传入共享连接池。
        self.pool = pool
        # 内存分支用于不依赖数据库的测试；锁保证并发 pop 不重复消费。
        self._items: dict[str, PendingWrite] = {}
        self._lock = asyncio.Lock()

    async def create(
        self,
        tool_name: str,
        trace_id: str,
        authorization: str,
        payload: dict[str, Any],
        preview: dict[str, Any],
        thread_id: str = "",
        idempotency_key: str = "",
    ) -> tuple[str, float]:
        """签发一次性 token，返回 token 与过期时间戳。"""
        if not authorization:
            raise ValueError("写入操作缺少登录凭据，无法签发确认凭证")
        token = secrets.token_urlsafe(32)
        # 幂等键在签发时就固定，确认重试沿用同一个键，业务侧据此去重。
        idempotency_key = idempotency_key or uuid4().hex
        expires_at = time.time() + self.ttl_seconds
        if self.pool is not None:
            async with self.pool.connection() as connection:
                # 每次签发顺带清理过期行，确认表不会随使用无限增长。
                await connection.execute(
                    "DELETE FROM ai.confirmations WHERE expires_at <= now()"
                )
                await connection.execute(
                    """
                    INSERT INTO ai.confirmations
                        (token_hash, tool_name, trace_id, authorization_hash,
                         payload, preview, expires_at, thread_id, idempotency_key)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        _digest(token),
                        tool_name,
                        trace_id,
                        _digest(authorization),
                        Jsonb(payload),
                        Jsonb(preview),
                        datetime.fromtimestamp(expires_at, UTC),
                        thread_id,
                        idempotency_key,
                    ),
                )
            return token, expires_at
        async with self._lock:
            self._purge_expired()
            self._items[token] = PendingWrite(
                tool_name=tool_name,
                trace_id=trace_id,
                idempotency_key=idempotency_key,
                authorization_hash=_digest(authorization),
                payload=payload,
                preview=preview,
                expires_at=expires_at,
                thread_id=thread_id,
            )
        return token, expires_at

    async def pop(self, token: str) -> PendingWrite | None:
        """测试与评估直接取用；生产确认必须走 consume 校验账号归属。"""
        if self.pool is not None:
            async with self.pool.connection() as connection:
                cursor = await connection.execute(
                    """
                    DELETE FROM ai.confirmations WHERE token_hash = %s
                    RETURNING tool_name, trace_id, authorization_hash,
                              payload, preview, expires_at, thread_id, idempotency_key
                    """,
                    (_digest(token),),
                )
                row = await cursor.fetchone()
            if row is None:
                return None
            item = _pending_from_row(row)
            return item if item.expires_at > time.time() else None
        async with self._lock:
            self._purge_expired()
            item = self._items.pop(token, None)
        if item and item.expires_at <= time.time():
            return None
        return item

    async def consume(self, token: str, authorization: str) -> tuple[str, PendingWrite | None]:
        """先核对凭证归属再原子删除，避免其他账号恶意烧毁 token。"""
        if self.pool is not None:
            token_hash = _digest(token)
            async with self.pool.connection() as connection:
                cursor = await connection.execute(
                    """
                    SELECT authorization_hash, expires_at FROM ai.confirmations
                    WHERE token_hash = %s
                    """,
                    (token_hash,),
                )
                row = await cursor.fetchone()
                if row is None or row["expires_at"].timestamp() <= time.time():
                    return "expired", None
                if not secrets.compare_digest(
                    row["authorization_hash"], _digest(authorization or "")
                ):
                    return "forbidden", None
                # DELETE ... RETURNING 是单条原子语句，并发确认只有一个能拿到行。
                cursor = await connection.execute(
                    """
                    DELETE FROM ai.confirmations WHERE token_hash = %s
                    RETURNING tool_name, trace_id, authorization_hash,
                              payload, preview, expires_at, thread_id, idempotency_key
                    """,
                    (token_hash,),
                )
                row = await cursor.fetchone()
            if row is None:
                return "expired", None
            return "ok", _pending_from_row(row)
        async with self._lock:
            self._purge_expired()
            item = self._items.get(token)
            if item is None:
                return "expired", None
            if not secrets.compare_digest(
                item.authorization_hash, _digest(authorization or "")
            ):
                return "forbidden", None
            self._items.pop(token, None)
        return "ok", item

    async def inspect(self, token: str, authorization: str) -> tuple[str, PendingWrite | None]:
        """只读查看凭证状态，用于拒绝或取消动作的审计，不消费 token。"""
        if self.pool is not None:
            token_hash = _digest(token)
            async with self.pool.connection() as connection:
                cursor = await connection.execute(
                    """
                    SELECT tool_name, trace_id, authorization_hash, payload,
                           preview, expires_at, thread_id, idempotency_key
                    FROM ai.confirmations WHERE token_hash = %s
                    """,
                    (token_hash,),
                )
                row = await cursor.fetchone()
            if row is None or row["expires_at"].timestamp() <= time.time():
                return "expired", _pending_from_row(row) if row else None
            if not secrets.compare_digest(
                row["authorization_hash"], _digest(authorization or "")
            ):
                return "forbidden", _pending_from_row(row)
            return "ok", _pending_from_row(row)
        async with self._lock:
            item = self._items.get(token)
        if item is None or item.expires_at <= time.time():
            return "expired", item
        if not secrets.compare_digest(item.authorization_hash, _digest(authorization or "")):
            return "forbidden", item
        return "ok", item

    def _purge_expired(self) -> None:
        """内存实现每次签发时顺带清理过期项，避免字典无限增长。"""
        now = time.time()
        expired = [token for token, item in self._items.items() if item.expires_at <= now]
        for token in expired:
            self._items.pop(token, None)
