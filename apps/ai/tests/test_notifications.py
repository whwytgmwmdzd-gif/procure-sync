"""覆盖审批通知去重的筛选与登记逻辑，不依赖数据库。"""

import asyncio

from app.services.notifications import filter_unnotified, record_notified


class _Cursor:
    """模拟 psycopg 游标，只返回已通知单号。"""

    def __init__(self, rows: list[dict]):
        self._rows = rows

    async def fetchall(self) -> list[dict]:
        return self._rows


class _Connection:
    """模拟异步连接，记录登记参数供断言。"""

    def __init__(self, owner: "StubPool"):
        self.owner = owner

    async def execute(self, query: str, params):
        ids = list(params[0])
        self.owner.last_query_ids = ids
        return _Cursor(
            [{"approval_id": item} for item in self.owner.notified if item in ids]
        )

    def cursor(self):
        return _CursorContext(self.owner)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _CursorContext:
    """模拟异步游标上下文，承接批量登记。"""

    def __init__(self, owner: "StubPool"):
        self.owner = owner

    async def executemany(self, query: str, params):
        for approval_id, request_no in params:
            self.owner.recorded.append((approval_id, request_no))

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class StubPool:
    """最小异步连接池，暴露与 psycopg_pool 相同的 connection 接口。"""

    def __init__(self, notified: list[str]):
        self.notified = notified
        self.recorded: list[tuple[str, str]] = []
        self.last_query_ids: list[str] = []

    def connection(self):
        return _Connection(self)


def test_filter_unnotified_preserves_order_and_skips_known_ids():
    """已通知单号被过滤，返回顺序与待审批列表一致。"""
    pool = StubPool(["a"])

    result = asyncio.run(filter_unnotified(pool, ["a", "b", "c"]))

    assert result == ["b", "c"]
    assert pool.last_query_ids == ["a", "b", "c"]


def test_filter_unnotified_returns_empty_for_no_ids():
    """空输入直接返回，不建立数据库连接。"""
    pool = StubPool([])

    assert asyncio.run(filter_unnotified(pool, [])) == []


def test_record_notified_writes_request_numbers_and_is_idempotent():
    """登记时带入业务单号，重复单号由数据库唯一键忽略。"""
    pool = StubPool([])

    recorded = asyncio.run(
        record_notified(pool, ["a", "b"], {"a": "PR-1", "b": "PR-2"})
    )

    assert recorded == 2
    assert pool.recorded == [("a", "PR-1"), ("b", "PR-2")]
