"""共享异步连接池，数据库离线时仍允许健康检查和纯对话启动。"""

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import get_settings


def create_pool() -> AsyncConnectionPool:
    """按需连接数据库，避免启动时无限等待数据库。"""
    return AsyncConnectionPool(
        get_settings().database_dsn,
        open=False,
        min_size=0,
        max_size=5,
        timeout=5,
        kwargs={"row_factory": dict_row, "connect_timeout": 5},
    )
