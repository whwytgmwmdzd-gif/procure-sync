"""MCP 会话存储：Mcp-Session-Id 只保存在进程内，重启后客户端重新初始化。"""

import asyncio
import hashlib
import secrets
import time
from dataclasses import dataclass, field


def _digest(value: str) -> str:
    """登录凭据只保存摘要，避免会话表泄露可直接使用的 Bearer。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass
class McpSession:
    """一次 MCP 会话的归属、客户端信息与协商版本。"""

    id: str
    user_id: str
    authorization_hash: str
    client_name: str
    client_version: str
    protocol_version: str
    created_at: float
    last_seen: float
    # 会话内最近一次工具调用的来源标记，固定为 mcp。
    source: str = "mcp"
    # 预留给后续实现服务端通知，当前不生成 SSE 事件。
    notifications: list[dict] = field(default_factory=list)


class McpSessionStore:
    """进程内会话仓库；带空闲过期与容量上限，适合单实例部署。"""

    def __init__(self, ttl_seconds: int = 1800, max_sessions: int = 256):
        """保存空闲有效期与会话上限，容量满时淘汰最久未使用项。"""
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self._items: dict[str, McpSession] = {}
        self._lock = asyncio.Lock()

    async def create(
        self,
        *,
        user_id: str,
        authorization: str,
        client_name: str,
        client_version: str,
        protocol_version: str,
    ) -> McpSession:
        """初始化新会话并返回随机 Mcp-Session-Id。"""
        now = time.time()
        session = McpSession(
            id=secrets.token_urlsafe(24),
            user_id=user_id,
            authorization_hash=_digest(authorization or ""),
            client_name=client_name or "unknown",
            client_version=client_version or "",
            protocol_version=protocol_version,
            created_at=now,
            last_seen=now,
        )
        async with self._lock:
            self._purge(now)
            while len(self._items) >= self.max_sessions:
                oldest = min(self._items.values(), key=lambda item: item.last_seen)
                self._items.pop(oldest.id, None)
            self._items[session.id] = session
        return session

    async def get(self, session_id: str) -> McpSession | None:
        """读取并刷新会话活跃时间；不存在或过期返回 None。"""
        if not session_id:
            return None
        async with self._lock:
            now = time.time()
            self._purge(now)
            session = self._items.get(session_id)
            if session is None:
                return None
            session.last_seen = now
            return session

    async def delete(self, session_id: str) -> bool:
        """客户端主动结束会话，返回是否确实删除。"""
        async with self._lock:
            return self._items.pop(session_id, None) is not None

    def _purge(self, now: float) -> None:
        """清理空闲超过 TTL 的会话，避免长期运行后无限增长。"""
        expired = [
            session_id
            for session_id, session in self._items.items()
            if now - session.last_seen > self.ttl_seconds
        ]
        for session_id in expired:
            self._items.pop(session_id, None)

    def authorization_matches(self, session: McpSession, authorization: str) -> bool:
        """确认后续请求仍使用签发会话时的同一登录凭据。"""
        return secrets.compare_digest(session.authorization_hash, _digest(authorization or ""))
