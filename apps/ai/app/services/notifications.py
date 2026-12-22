"""审批通知去重状态：只服务 n8n 内部桥接，不保存业务判断。"""

from collections.abc import Iterable

from psycopg_pool import AsyncConnectionPool


async def filter_unnotified(pool: AsyncConnectionPool, ids: Iterable[str]) -> list[str]:
    """返回尚未发送过审批通知的单号，供 n8n 决定本轮通知范围。"""
    ordered_ids = [str(item) for item in ids if item]
    if not ordered_ids:
        return []
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "SELECT approval_id FROM ai.approval_notifications WHERE approval_id = ANY(%s)",
            (ordered_ids,),
        )
        rows = await cursor.fetchall()
    notified = {str(row["approval_id"]) for row in rows}
    return [item for item in ordered_ids if item not in notified]


async def record_notified(
    pool: AsyncConnectionPool,
    ids: Iterable[str],
    request_nos: dict[str, str] | None = None,
) -> int:
    """通知发送成功后登记单号；重复登记不报错，便于失败重试。"""
    ordered_ids = [str(item) for item in ids if item]
    if not ordered_ids:
        return 0
    request_nos = request_nos or {}
    async with pool.connection() as connection:
        async with connection.cursor() as cursor:
            await cursor.executemany(
                """
                INSERT INTO ai.approval_notifications (approval_id, request_no)
                VALUES (%s, %s)
                ON CONFLICT (approval_id) DO NOTHING
                """,
                [(item, str(request_nos.get(item) or "")) for item in ordered_ids],
            )
    return len(ordered_ids)
