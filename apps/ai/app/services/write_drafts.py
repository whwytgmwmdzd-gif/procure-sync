"""通用多轮写操作草稿：保存收集状态，并在明确确认后调用业务事务。"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.services.business_api import BusinessAPI, BusinessError
from app.services.write_operations import (
    SUPPLIER_BATCH_OPERATION,
    OperationSpec,
    get_operation,
)

# 确认词和否定词由代码校验，不能把是否写库交给模型自由判断。
CONFIRM_PATTERN = re.compile(
    r"(确认创建|确认生成|可以创建|执行创建|开始创建|没问题|就这样|同意创建)"
)
CANCEL_PATTERN = re.compile(r"(不要创建|先不创建|暂不创建|别创建|取消创建)")


def confirmation_is_explicit(text: str) -> bool:
    """只有明确的肯定表达才允许执行写操作，普通提问继续留在待确认状态。"""
    normalized = re.sub(r"\s+", "", text or "")
    return bool(
        normalized
        and CONFIRM_PATTERN.search(normalized)
        and not CANCEL_PATTERN.search(normalized)
    )


def _normalize_text(value: Any) -> str:
    """去除用户输入两侧空白，并限制异常对象被直接写入数据库。"""
    return str(value).strip() if value is not None else ""


def _blank_items(count: int, spec: OperationSpec) -> list[dict[str, Any]]:
    """按操作允许的最大数量创建固定槽位，后续轮次只更新指定序号。"""
    if not 1 <= count <= spec.max_items:
        raise ValueError(f"{spec.label}一次只能处理 1 到 {spec.max_items} 项")
    return [{"index": index} for index in range(1, count + 1)]


def _resize_items(
    existing: list[dict[str, Any]],
    count: int,
    spec: OperationSpec,
) -> list[dict[str, Any]]:
    """用户修正总数量时保留仍有效的已填内容，并补齐或裁剪槽位。"""
    items = _blank_items(count, spec)
    for item in existing:
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if 1 <= index <= count:
            items[index - 1].update(item)
    return items


def merge_items(
    existing: list[dict[str, Any]],
    count: int,
    updates: list[dict[str, Any]],
    spec: OperationSpec,
) -> list[dict[str, Any]]:
    """把本轮稀疏字段合并到指定槽位，避免模型重复提交完整历史。"""
    items = _resize_items(existing, count, spec)
    for update in updates:
        try:
            index = int(update.get("index"))
        except (TypeError, ValueError):
            continue
        if not 1 <= index <= count:
            continue
        target = items[index - 1]
        for field in spec.fields:
            value = update.get(field)
            if value is None:
                continue
            # 明细数组需要整体替换，普通文本字段只在非空时覆盖旧值。
            if isinstance(value, list):
                if value:
                    target[field] = value
                continue
            normalized = _normalize_text(value)
            if normalized:
                target[field] = normalized
    return items


def duplicate_codes(items: list[dict[str, Any]], field: str = "code") -> list[str]:
    """在提交业务接口前找出批内重复编码。"""
    codes = [_normalize_text(item.get(field)) for item in items if item.get(field)]
    return sorted({code for code in codes if codes.count(code) > 1})


def _question(
    spec: OperationSpec,
    count: int,
    items: list[dict[str, Any]],
    missing: list[dict[str, Any]],
    duplicates: list[str],
) -> str:
    """生成确定性追问或确认文案，模型只负责自然表达。"""
    if missing:
        details = "；".join(
            f"第 {item['index']} {spec.item_unit}缺{'、'.join(item['labels'])}"
            for item in missing
        )
        return (
            f"{spec.object_label}还需要补充 {len(missing)} {spec.item_unit}信息：{details}。"
            "请按“第几项：字段名和值”继续提供。"
        )
    if duplicates:
        return f"{spec.object_label}的编码不能重复，请修改这些编码：{'、'.join(duplicates)}。"
    return (
        f"{count} {spec.item_unit}{spec.object_label}信息已齐全，请核对预览；"
        "回复“确认创建”后才会写入系统。"
    )


def _payload_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """兼容旧供应商草稿使用 suppliers 字段的存量数据，新草稿统一使用 items。"""
    items = payload.get("items")
    if isinstance(items, list):
        return items
    suppliers = payload.get("suppliers")
    return suppliers if isinstance(suppliers, list) else []


def _public_draft(row: dict[str, Any], spec: OperationSpec) -> dict[str, Any]:
    """把数据库行整理成 n8n 和前端可直接展示的结构。"""
    payload = row.get("payload") or {}
    missing = row.get("missing_fields") or []
    items = _payload_items(payload)
    duplicates = duplicate_codes(items) if "code" in spec.fields else []
    count = int(payload.get("requested_count") or len(items) or 1)
    return {
        "id": str(row["id"]),
        "operation": spec.key,
        "operation_label": spec.label,
        "status": row["status"],
        "requested_count": count,
        "items": items,
        "missing_fields": missing,
        "duplicate_codes": duplicates,
        "question": _question(spec, count, items, missing, duplicates),
        "preview_markdown": (
            spec.preview_markdown(items) if not missing and not duplicates else ""
        ),
        "error": row.get("error"),
        "expires_at": row["expires_at"].isoformat(),
    }


class WriteDraftStore:
    """通用写操作草稿仓库，供应商、物料和采购单共用同一状态机。"""

    def __init__(self, pool: AsyncConnectionPool, ttl_seconds: int = 3600):
        """保存共享连接池和草稿有效期。"""
        self.pool = pool
        self.ttl_seconds = ttl_seconds

    async def current(
        self,
        session_id: str,
        user_id: str,
        operation: str,
    ) -> dict[str, Any] | None:
        """返回当前会话指定操作的活动草稿。"""
        spec = get_operation(operation)
        async with self.pool.connection() as connection:
            await self._expire_rows(connection)
            cursor = await connection.execute(
                """
                SELECT id, status, payload, missing_fields, error, expires_at
                FROM ai.write_drafts
                WHERE session_id = %s AND user_id = %s AND operation = %s
                  AND status IN ('collecting', 'pending_confirm')
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (session_id, user_id, operation),
            )
            row = await cursor.fetchone()
        return _public_draft(row, spec) if row else None

    async def current_active(
        self,
        session_id: str,
        user_id: str,
        allowed_permissions: frozenset[str] | None = None,
    ) -> dict[str, Any] | None:
        """返回当前用户有权操作的最新活动草稿，供 n8n 跳过慢分类。"""
        async with self.pool.connection() as connection:
            await self._expire_rows(connection)
            cursor = await connection.execute(
                """
                SELECT operation, id, status, payload, missing_fields, error, expires_at
                FROM ai.write_drafts
                WHERE session_id = %s AND user_id = %s
                  AND status IN ('collecting', 'pending_confirm')
                ORDER BY updated_at DESC
                LIMIT 20
                """,
                (session_id, user_id),
            )
            rows = await cursor.fetchall()
        # 权限可能在草稿创建后被撤销，读取时再次过滤，避免越权操作旧草稿。
        for row in rows:
            try:
                spec = get_operation(row["operation"])
            except KeyError:
                continue
            if allowed_permissions is not None and spec.permission not in allowed_permissions:
                continue
            return _public_draft(row, spec)
        return None

    async def upsert(
        self,
        session_id: str,
        user_id: str,
        operation: str,
        requested_count: int,
        updates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """创建或补全当前会话草稿，并按规范计算缺失项。"""
        spec = get_operation(operation)
        expires_at = datetime.now(UTC) + timedelta(seconds=self.ttl_seconds)
        async with self.pool.connection() as connection:
            await self._expire_rows(connection)
            cursor = await connection.execute(
                """
                SELECT id, status, payload
                FROM ai.write_drafts
                WHERE session_id = %s AND user_id = %s AND operation = %s
                  AND status IN ('collecting', 'pending_confirm')
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (session_id, user_id, operation),
            )
            existing = await cursor.fetchone()
            existing_payload = (existing or {}).get("payload") or {}
            # 兼容升级前保存的供应商草稿，避免用户补充信息时丢失第一轮内容。
            existing_items = _payload_items(existing_payload)
            items = merge_items(existing_items, requested_count, updates, spec)
            missing = spec.missing_fields(items)
            duplicates = duplicate_codes(items) if "code" in spec.fields else []
            status = "collecting" if missing or duplicates else "pending_confirm"
            payload = {"requested_count": requested_count, "items": items}

            if existing:
                cursor = await connection.execute(
                    """
                    UPDATE ai.write_drafts
                    SET status = %s, payload = %s, missing_fields = %s,
                        expires_at = %s, updated_at = now(), error = NULL
                    WHERE id = %s
                    RETURNING id, status, payload, missing_fields, error, expires_at
                    """,
                    (
                        status,
                        Jsonb(payload),
                        Jsonb(missing),
                        expires_at,
                        existing["id"],
                    ),
                )
            else:
                cursor = await connection.execute(
                    """
                    INSERT INTO ai.write_drafts
                        (id, session_id, user_id, operation, status, payload,
                         missing_fields, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, status, payload, missing_fields, error, expires_at
                    """,
                    (
                        uuid4(),
                        session_id,
                        user_id,
                        operation,
                        status,
                        Jsonb(payload),
                        Jsonb(missing),
                        expires_at,
                    ),
                )
            returned = await cursor.fetchone()
            # 同一会话只保留当前操作的活动草稿；用户切换业务对象时自动结束旧草稿。
            await connection.execute(
                """
                UPDATE ai.write_drafts
                SET status = 'cancelled', updated_at = now()
                WHERE session_id = %s AND user_id = %s
                  AND id <> %s
                  AND status IN ('collecting', 'pending_confirm')
                """,
                (session_id, user_id, returned["id"]),
            )
        return _public_draft(returned, spec)

    async def confirm(
        self,
        session_id: str,
        user_id: str,
        operation: str,
        authorization: str,
        business: BusinessAPI,
    ) -> dict[str, Any]:
        """锁定待确认草稿后调用目标业务接口，成功和失败都落状态。"""
        spec = get_operation(operation)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, payload, missing_fields, expires_at
                FROM ai.write_drafts
                WHERE session_id = %s AND user_id = %s AND operation = %s
                  AND status = 'pending_confirm' AND expires_at > now()
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                (session_id, user_id, operation),
            )
            row = await cursor.fetchone()
            if not row:
                return {
                    "ok": False,
                    "error": {
                        "code": "draft_not_ready",
                        "message": "当前没有可确认的写操作草案，请先补齐信息。",
                    },
                }
            items = (row.get("payload") or {}).get("items") or []
            missing = spec.missing_fields(items)
            duplicates = duplicate_codes(items) if "code" in spec.fields else []
            if missing or duplicates:
                return {
                    "ok": False,
                    "error": {
                        "code": "draft_incomplete",
                        "message": _question(spec, len(items), items, missing, duplicates),
                    },
                }
            # 先原子切到 confirming，另一个并发请求拿不到同一张待确认行。
            await connection.execute(
                """
                UPDATE ai.write_drafts
                SET status = 'confirming', updated_at = now()
                WHERE id = %s
                """,
                (row["id"],),
            )

        try:
            created = await business.post(
                spec.endpoint,
                authorization,
                spec.api_payload(items),
            )
        except BusinessError as error:
            await self._mark_failed(row["id"], error.code, error.message)
            return {"ok": False, "error": {"code": error.code, "message": error.message}}
        except Exception:
            message = f"{spec.label}失败，请稍后重试。"
            await self._mark_failed(row["id"], "internal_error", message)
            return {"ok": False, "error": {"code": "internal_error", "message": message}}

        async with self.pool.connection() as connection:
            await connection.execute(
                """
                UPDATE ai.write_drafts
                SET status = 'completed', result = %s, error = NULL,
                    updated_at = now(), expires_at = now() + interval '10 minutes'
                WHERE id = %s
                """,
                (Jsonb(created), row["id"]),
            )
        return {"ok": True, "data": created, "error": None}

    async def cancel(
        self,
        session_id: str,
        user_id: str,
        operation: str,
    ) -> dict[str, Any]:
        """用户放弃创建时原子结束活动草稿。"""
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id
                FROM ai.write_drafts
                WHERE session_id = %s AND user_id = %s AND operation = %s
                  AND status IN ('collecting', 'pending_confirm')
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                (session_id, user_id, operation),
            )
            row = await cursor.fetchone()
            if not row:
                return {
                    "ok": False,
                    "error": {
                        "code": "draft_not_ready",
                        "message": "当前没有可取消的写操作草案。",
                    },
                }
            await connection.execute(
                "UPDATE ai.write_drafts SET status = 'cancelled', updated_at = now() WHERE id = %s",
                (row["id"],),
            )
        return {"ok": True, "data": {"cancelled": True}, "error": None}

    async def _mark_failed(self, draft_id: Any, code: str, message: str) -> None:
        """业务拒绝时恢复为可编辑状态，让用户修改后再次确认。"""
        async with self.pool.connection() as connection:
            await connection.execute(
                """
                UPDATE ai.write_drafts
                SET status = 'collecting', error = %s, updated_at = now()
                WHERE id = %s
                """,
                (Jsonb({"code": code, "message": message}), draft_id),
            )

    async def _expire_rows(self, connection: Any) -> None:
        """清理已过期活动行，避免旧草稿阻塞下一轮请求。"""
        await connection.execute(
            """
            UPDATE ai.write_drafts
            SET status = 'expired', updated_at = now()
            WHERE status IN ('collecting', 'pending_confirm', 'confirming')
              AND expires_at <= now()
            """
        )


class SupplierDraftStore:
    """保留供应商旧接口的薄适配器，底层复用通用 WriteDraftStore。"""

    def __init__(self, pool: AsyncConnectionPool, ttl_seconds: int = 3600):
        """创建底层通用存储。"""
        self._store = WriteDraftStore(pool, ttl_seconds)

    async def current(self, session_id: str, user_id: str) -> dict[str, Any] | None:
        """读取供应商活动草稿。"""
        return await self._store.current(session_id, user_id, SUPPLIER_BATCH_OPERATION)

    async def upsert(
        self,
        session_id: str,
        user_id: str,
        requested_count: int,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """补全供应商草稿。"""
        return await self._store.upsert(
            session_id,
            user_id,
            SUPPLIER_BATCH_OPERATION,
            requested_count,
            items,
        )

    async def confirm(
        self,
        session_id: str,
        user_id: str,
        authorization: str,
        business: BusinessAPI,
    ) -> dict[str, Any]:
        """确认供应商草稿。"""
        return await self._store.confirm(
            session_id,
            user_id,
            SUPPLIER_BATCH_OPERATION,
            authorization,
            business,
        )

    async def cancel(self, session_id: str, user_id: str) -> dict[str, Any]:
        """取消供应商草稿。"""
        return await self._store.cancel(session_id, user_id, SUPPLIER_BATCH_OPERATION)


def merge_supplier_slots(
    existing: list[dict[str, Any]],
    count: int,
    updates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """兼容旧测试和调用方的供应商字段合并。"""
    return merge_items(
        existing,
        count,
        updates,
        get_operation(SUPPLIER_BATCH_OPERATION),
    )


def supplier_missing_fields(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """兼容旧测试的供应商缺失字段计算。"""
    return get_operation(SUPPLIER_BATCH_OPERATION).missing_fields(items)


def duplicate_supplier_codes(items: list[dict[str, Any]]) -> list[str]:
    """兼容旧测试的供应商编码重复检查。"""
    return duplicate_codes(items)


def supplier_preview_markdown(items: list[dict[str, Any]]) -> str:
    """兼容旧测试的供应商预览。"""
    return get_operation(SUPPLIER_BATCH_OPERATION).preview_markdown(items)


def supplier_question(
    count: int,
    items: list[dict[str, Any]],
    missing: list[dict[str, Any]],
    duplicates: list[str],
) -> str:
    """兼容旧测试的供应商确认文案。"""
    return _question(
        get_operation(SUPPLIER_BATCH_OPERATION),
        count,
        items,
        missing,
        duplicates,
    )
