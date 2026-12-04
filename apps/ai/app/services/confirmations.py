"""写入类工具的一次性确认凭证，默认保存在单进程内存。"""

import asyncio
import secrets
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class PendingWrite:
    """等待用户确认的写操作，token 使用一次后立即失效。"""

    tool_name: str
    trace_id: str
    authorization: str
    payload: dict[str, Any]
    preview: dict[str, Any]
    expires_at: float


class ConfirmationStore:
    """内存确认仓库；多实例部署时必须替换为共享存储。"""

    def __init__(self, ttl_seconds: int = 300):
        """TTL 进入凭证，避免草案长期停留在可执行状态。"""
        # 写入类操作只允许在有效期内确认。
        self.ttl_seconds = ttl_seconds
        # 简单字典足够单实例开发使用，锁保证并发 pop 不重复消费。
        self._items: dict[str, PendingWrite] = {}
        # 异步锁覆盖创建与消费两个动作。
        self._lock = asyncio.Lock()

    async def create(
        self,
        tool_name: str,
        trace_id: str,
        authorization: str,
        payload: dict[str, Any],
        preview: dict[str, Any],
    ) -> tuple[str, float]:
        """签发一次性 token，返回 token 与过期时间戳。"""
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + self.ttl_seconds
        async with self._lock:
            self._purge_expired()
            self._items[token] = PendingWrite(
                tool_name=tool_name,
                trace_id=trace_id,
                authorization=authorization,
                payload=payload,
                preview=preview,
                expires_at=expires_at,
            )
        return token, expires_at

    async def pop(self, token: str) -> PendingWrite | None:
        """原子取出凭证；无论后续成功与否都不允许重复确认。"""
        async with self._lock:
            self._purge_expired()
            item = self._items.pop(token, None)
        if item and item.expires_at <= time.time():
            return None
        return item

    async def consume(self, token: str, authorization: str) -> tuple[str, PendingWrite | None]:
        """先核对草案所属登录凭据，再原子消费，避免其他账号恶意烧毁 token。"""
        async with self._lock:
            self._purge_expired()
            item = self._items.get(token)
            if item is None:
                return "expired", None
            if not authorization or item.authorization != authorization:
                return "forbidden", None
            self._items.pop(token, None)
        return "ok", item

    def _purge_expired(self) -> None:
        """在每次签发时顺带清理过期项，避免内存无限增长。"""
        now = time.time()
        expired = [token for token, item in self._items.items() if item.expires_at <= now]
        for token in expired:
            self._items.pop(token, None)
