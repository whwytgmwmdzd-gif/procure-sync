"""工具启用状态：数据库持久化，进程内缓存供每次图运行时读取。"""

import logging
from typing import Any

from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)


class ToolSettingsStore:
    """管理员工具开关；连接池为空时使用进程内状态，便于单测离线运行。"""

    def __init__(self, pool: AsyncConnectionPool | None = None):
        """保存共享连接池，并初始化内存兜底状态。"""
        self.pool = pool
        # 停用集合只保存显式关闭的工具，未登记工具默认启用。
        self._disabled: set[str] = set()

    async def load(self) -> None:
        """启动时读取持久化开关；数据库不可用时保留空集合和默认启用。"""
        if self.pool is None:
            return
        try:
            async with self.pool.connection() as connection:
                cursor = await connection.execute(
                    "SELECT tool_name, enabled FROM ai.tool_settings WHERE enabled = false"
                )
                rows = await cursor.fetchall()
            self._disabled = {str(row["tool_name"]) for row in rows}
        except Exception:
            # 初始化脚本尚未执行时不应阻断聊天，健康检查会单独暴露数据库状态。
            logger.warning("读取工具启用状态失败，按默认启用处理", exc_info=True)

    def disabled(self) -> frozenset[str]:
        """返回当前停用工具集合，供注册表装配时一次性读取。"""
        return frozenset(self._disabled)

    def is_enabled(self, name: str) -> bool:
        """判断单个工具是否可执行；未登记的工具默认启用。"""
        return name not in self._disabled

    async def set_enabled(self, name: str, enabled: bool, updated_by: str) -> dict[str, Any]:
        """写入管理员开关并同步进程内缓存，失败时抛出异常由路由返回 503。"""
        if self.pool is not None:
            async with self.pool.connection() as connection:
                await connection.execute(
                    """
                    INSERT INTO ai.tool_settings (tool_name, enabled, updated_by, updated_at)
                    VALUES (%s, %s, %s, now())
                    ON CONFLICT (tool_name) DO UPDATE
                    SET enabled = EXCLUDED.enabled,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = now()
                    """,
                    (name, enabled, updated_by),
                )
        if enabled:
            self._disabled.discard(name)
        else:
            self._disabled.add(name)
        return {"tool_name": name, "enabled": enabled, "updated_by": updated_by}


# 进程级默认存储；应用启动时替换为带连接池的实例，测试可直接修改内存状态。
_store = ToolSettingsStore()


def configure_tool_settings(store: ToolSettingsStore) -> None:
    """应用启动或测试显式切换工具开关存储。"""
    global _store
    _store = store


def get_tool_settings_store() -> ToolSettingsStore:
    """供注册表与 API 共用同一份开关缓存。"""
    return _store
