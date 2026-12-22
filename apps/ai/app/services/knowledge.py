"""知识库文档生命周期、版本快照、回滚与幂等重建索引。"""

import hashlib
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.services.documents import split_text, vector_literal
from app.services.embedding import EmbeddingProvider
from app.services.knowledge_access import (
    normalize_visibility,
    parse_optional_timestamp,
)

# 支持的生命周期状态；过期状态由已发布文档的 expires_at 自动推导。
DOCUMENT_STATUSES = ("draft", "pending_review", "published", "expired", "archived")
# 版本动作用于审计当前快照因何产生。
VERSION_ACTIONS = ("create", "edit", "publish", "rollback", "reindex", "migration")
# 单文档切块上限与上传接口保持一致，避免单文档占用过多存储。
MAX_CHUNKS = 2000
# 未传入编辑字段时保持数据库原值，空字符串则表示显式清空日期。
UNSET = object()


def actor_from_user(user: dict[str, Any] | None) -> dict[str, str]:
    """提取审计所需的最小身份字段，不保存登录凭据。"""
    current = user or {}
    return {
        "id": str(current.get("id") or ""),
        "name": str(current.get("displayName") or current.get("id") or "系统"),
        "role": str(current.get("role") or ""),
    }


def actor_label(actor: dict[str, str]) -> str:
    """在版本上展示操作人姓名，完整用户 ID 保留在 audit 字段。"""
    return actor.get("name") or actor.get("id") or "系统"


def actor_audit(actor: dict[str, str], **extra: Any) -> dict[str, Any]:
    """组装版本审计元数据，所有状态变化均可追溯到当前会话。"""
    return {
        "actor_id": actor.get("id") or "",
        "actor_name": actor.get("name") or "",
        "actor_role": actor.get("role") or "",
        **extra,
    }


def effective_document_status(row: dict[str, Any]) -> str:
    """把已到失效时间的已发布文档视为过期，同时不改写历史状态。"""
    status = str(row.get("status") or "draft")
    expires_at = row.get("expires_at")
    if isinstance(expires_at, datetime) and expires_at.tzinfo is None:
        # 测试或旧数据可能给出无时区时间，按项目约定视为 UTC，避免与当前时间比较报错。
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if (
        status == "published"
        and isinstance(expires_at, datetime)
        and expires_at <= datetime.now(timezone.utc)
    ):
        return "expired"
    return status


def validate_transition(
    current_status: str,
    action: str,
    *,
    review_decision: str = "",
) -> str:
    """校验生命周期动作并返回目标状态；非法流转直接拒绝。"""
    if current_status not in DOCUMENT_STATUSES:
        raise ValueError(f"未知文档状态：{current_status}")
    if action == "submit":
        if current_status != "draft":
            raise ValueError("只有草稿可以提交审核")
        return "pending_review"
    if action == "approve":
        if current_status != "pending_review":
            raise ValueError("只有待审文档可以审核通过")
        return "pending_review"
    if action == "reject":
        if current_status != "pending_review":
            raise ValueError("只有待审文档可以驳回")
        return "draft"
    if action == "publish":
        if current_status != "pending_review":
            raise ValueError("只有待审文档可以发布")
        if review_decision != "approved":
            raise ValueError("文档尚未审核通过，不能发布")
        return "published"
    if action == "archive":
        if current_status == "archived":
            raise ValueError("文档已经归档")
        return "archived"
    if action == "edit":
        if current_status not in {"draft", "published"}:
            raise ValueError("只有草稿或已发布文档可以编辑")
        return "draft"
    if action == "rollback":
        return "published"
    if action == "reindex":
        return current_status
    raise ValueError(f"不支持的文档动作：{action}")


def reindex_signature(
    content: str,
    chunk_size: int,
    overlap: int,
    embedding_provider: str,
    embedding_dim: int,
) -> str:
    """生成重建索引幂等指纹；内容、切块参数或向量空间变化才需要新版本。"""
    payload = (
        f"{chunk_size}:{overlap}:{embedding_provider}:{embedding_dim}\n{content}"
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _validate_chunking(chunk_size: int, overlap: int) -> None:
    """切块参数必须能持续向前推进。"""
    if chunk_size < 50 or chunk_size > 10000:
        raise ValueError("chunk_size 必须在 50 到 10000 之间")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap 必须非负且小于 chunk_size")


def _split_with_limit(content: str, chunk_size: int, overlap: int) -> list[str]:
    """切块后再次校验片段数量，避免异常文本耗尽数据库资源。"""
    _validate_chunking(chunk_size, overlap)
    chunks = split_text(content, chunk_size, overlap)
    if len(chunks) > MAX_CHUNKS:
        raise ValueError(f"片段数超过 {MAX_CHUNKS}，请增大 chunk_size 或拆分文件")
    return chunks


async def _embed_chunks(
    provider: EmbeddingProvider,
    chunks: list[str],
) -> list[list[float]]:
    """分批生成向量，避免一次请求过大。"""
    vectors: list[list[float]] = []
    for start in range(0, len(chunks), 32):
        vectors.extend(await provider.embed(chunks[start : start + 32]))
    return vectors


def _content_sha256(content: str) -> str:
    """记录正文摘要，便于识别相邻版本内容是否一致。"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _version_meta(
    base_meta: dict[str, Any] | None,
    *,
    chunk_size: int,
    overlap: int,
    department: str,
    visibility_scope: str,
    visibility_roles: list[str],
    visibility_departments: list[str],
    effective_from: datetime | None,
    expires_at: datetime | None,
    legacy_version: str = "",
) -> dict[str, Any]:
    """把切块与可见性配置写入版本快照，回滚时可完整恢复元数据。"""
    meta = dict(base_meta or {})
    # 正文摘要由当前内容重新计算，不能把上一版本的派生摘要带入新快照。
    meta.pop("content_sha256", None)
    meta.update(
        {
            "chunk_size": chunk_size,
            "overlap": overlap,
            "department": department,
            "visibility_scope": visibility_scope,
            "visibility_roles": visibility_roles,
            "visibility_departments": visibility_departments,
            "effective_from": effective_from.isoformat() if effective_from else "",
            "expires_at": expires_at.isoformat() if expires_at else "",
        }
    )
    if legacy_version:
        meta["version"] = legacy_version
    return meta


def _document_meta(
    version_meta: dict[str, Any],
    content: str,
    legacy_version: str = "",
) -> dict[str, Any]:
    """文档当前 meta 与版本快照保持一致，并补充正文摘要。"""
    meta = dict(version_meta)
    meta["content_sha256"] = _content_sha256(content)
    if legacy_version:
        meta["version"] = legacy_version
    return meta


def _serialize_version(row: dict[str, Any]) -> dict[str, Any]:
    """版本摘要不返回完整正文与向量，降低列表响应体积。"""
    return {
        "id": str(row["id"]),
        "version_no": int(row["version_no"]),
        "filename": str(row["filename"]),
        "content_type": str(row["content_type"]),
        "action": str(row["action"]),
        "lifecycle_status": str(row["lifecycle_status"]),
        "source_version_no": row.get("source_version_no"),
        "chunk_size": int(row["chunk_size"]),
        "overlap": int(row["overlap"]),
        "embedding_provider": str(row["embedding_provider"]),
        "reviewed_by": str(row.get("reviewed_by") or ""),
        "reviewed_at": row.get("reviewed_at"),
        "published_by": str(row.get("published_by") or ""),
        "published_at": row.get("published_at"),
        "created_by": str(row.get("created_by") or ""),
        "created_at": row.get("created_at"),
        "audit": row.get("audit") or {},
        "content_length": int(row.get("content_length") or 0),
        "chunk_count": int(row.get("chunk_count") or 0),
        "meta": row.get("meta") or {},
    }


def _serialize_chunk(row: dict[str, Any]) -> dict[str, Any]:
    """切块预览只提供正文和轻量元数据，绝不返回向量。"""
    return {
        "chunk_index": int(row["chunk_index"]),
        "content": str(row["content"]),
        "meta": row.get("meta") or {},
    }


def _serialize_document(row: dict[str, Any]) -> dict[str, Any]:
    """统一管理列表与详情字段；status 使用按时间推导后的有效状态。"""
    return {
        "id": str(row["id"]),
        "filename": str(row["filename"]),
        "content_type": str(row["content_type"]),
        "embedding_provider": str(row["embedding_provider"]),
        "status": effective_document_status(row),
        "stored_status": str(row.get("status") or "draft"),
        "review_decision": str(row.get("review_decision") or ""),
        "visibility_scope": str(row.get("visibility_scope") or "all"),
        "visibility_roles": list(row.get("visibility_roles") or []),
        "visibility_departments": list(row.get("visibility_departments") or []),
        "department": str(row.get("department") or ""),
        "effective_from": row.get("effective_from"),
        "expires_at": row.get("expires_at"),
        "current_version_no": int(row.get("current_version_no") or 1),
        "version_count": int(row.get("version_count") or 0),
        "chunk_count": int(row.get("chunk_count") or 0),
        "created_by": str(row.get("created_by") or ""),
        "updated_by": str(row.get("updated_by") or ""),
        "reviewed_by": str(row.get("reviewed_by") or ""),
        "reviewed_at": row.get("reviewed_at"),
        "published_by": str(row.get("published_by") or ""),
        "published_at": row.get("published_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "meta": row.get("meta") or {},
    }


def _parse_uuid(value: str | UUID, label: str = "文档 ID") -> UUID:
    """统一转换为 UUID，非法 ID 转换为可读参数错误。"""
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}格式不正确") from error


async def _insert_snapshot_chunks(
    connection,
    version_id: UUID,
    chunks: list[str],
    vectors: list[list[float]],
) -> None:
    """写入版本快照切块，保留正文与向量供后续审计和回滚使用。"""
    async with connection.cursor() as cursor:
        await cursor.executemany(
            """INSERT INTO ai.document_version_chunks
            (id, version_id, chunk_index, content, embedding, meta)
            VALUES (%s, %s, %s, %s, %s::public.vector, %s)""",
            [
                (
                    uuid4(),
                    version_id,
                    index,
                    content,
                    vector_literal(vector),
                    Jsonb({"characters": len(content)}),
                )
                for index, (content, vector) in enumerate(zip(chunks, vectors, strict=True))
            ],
        )


async def _replace_live_chunks(
    connection,
    document_id: UUID,
    chunks: list[str],
    vectors: list[list[float]],
) -> None:
    """按序号覆盖当前切块并清理多余尾块，重复执行不会产生重复行。"""
    await connection.execute(
        "DELETE FROM ai.chunks WHERE document_id = %s AND chunk_index >= %s",
        (document_id, len(chunks)),
    )
    async with connection.cursor() as cursor:
        await cursor.executemany(
            """INSERT INTO ai.chunks
            (id, document_id, chunk_index, content, embedding, meta)
            VALUES (%s, %s, %s, %s, %s::public.vector, %s)
            ON CONFLICT (document_id, chunk_index) DO UPDATE SET
                content = EXCLUDED.content,
                embedding = EXCLUDED.embedding,
                meta = EXCLUDED.meta""",
            [
                (
                    uuid4(),
                    document_id,
                    index,
                    content,
                    vector_literal(vector),
                    Jsonb({"characters": len(content)}),
                )
                for index, (content, vector) in enumerate(zip(chunks, vectors, strict=True))
            ],
        )


async def _copy_version_chunks(
    connection,
    source_version_id: UUID,
    target_version_id: UUID,
    *,
    live_document_id: UUID | None = None,
) -> None:
    """复制快照切块；用于发布和回滚时保留完全一致的向量与正文。"""
    await connection.execute(
        """INSERT INTO ai.document_version_chunks
        (id, version_id, chunk_index, content, embedding, meta)
        SELECT gen_random_uuid(), %s, chunk_index, content, embedding, meta
        FROM ai.document_version_chunks
        WHERE version_id = %s""",
        (target_version_id, source_version_id),
    )
    if live_document_id is None:
        return
    await connection.execute(
        "DELETE FROM ai.chunks WHERE document_id = %s",
        (live_document_id,),
    )
    await connection.execute(
        """INSERT INTO ai.chunks
        (id, document_id, chunk_index, content, embedding, meta)
        SELECT gen_random_uuid(), %s, chunk_index, content, embedding, meta
        FROM ai.document_version_chunks
        WHERE version_id = %s""",
        (live_document_id, target_version_id),
    )


async def _insert_version(
    connection,
    *,
    document_id: UUID,
    version_no: int,
    filename: str,
    content_type: str,
    content: str,
    chunk_size: int,
    overlap: int,
    embedding_provider: str,
    meta: dict[str, Any],
    action: str,
    lifecycle_status: str,
    source_version_id: UUID | None,
    reviewed_by: str,
    reviewed_at: datetime | None,
    published_by: str,
    published_at: datetime | None,
    created_by: str,
    audit: dict[str, Any],
    signature: str | None,
) -> UUID:
    """插入一条不可变版本记录，版本号由文档行锁内递增保证唯一。"""
    version_id = uuid4()
    await connection.execute(
        """INSERT INTO ai.document_versions
        (id, document_id, version_no, filename, content_type, content,
         chunk_size, overlap, embedding_provider, meta, action, lifecycle_status,
         source_version_id, reviewed_by, reviewed_at, published_by, published_at,
         created_by, audit, reindex_signature)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s)""",
        (
            version_id,
            document_id,
            version_no,
            filename,
            content_type,
            content,
            chunk_size,
            overlap,
            embedding_provider,
            Jsonb(meta),
            action,
            lifecycle_status,
            source_version_id,
            reviewed_by,
            reviewed_at,
            published_by,
            published_at,
            created_by,
            Jsonb(audit),
            signature,
        ),
    )
    return version_id


async def _record_event(
    connection,
    *,
    document_id: UUID,
    version_no: int,
    action: str,
    from_status: str,
    to_status: str,
    actor: dict[str, str],
    detail: dict[str, Any] | None = None,
) -> None:
    """记录状态机、版本与权限相关动作的审计轨迹。"""
    await connection.execute(
        """INSERT INTO ai.document_events
        (id, document_id, version_no, action, from_status, to_status,
         actor_id, actor_name, detail)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            uuid4(),
            document_id,
            version_no,
            action,
            from_status,
            to_status,
            actor.get("id") or "",
            actor.get("name") or "",
            Jsonb(detail or {}),
        ),
    )


async def _fetch_locked_document(connection, document_id: UUID) -> dict[str, Any]:
    """锁定文档行并读取当前版本，串行化编辑、发布、回滚和重建索引。"""
    cursor = await connection.execute(
        """SELECT d.*, v.id AS current_version_id, v.content,
               v.chunk_size, v.overlap, v.meta AS version_meta,
               v.action AS version_action, v.reindex_signature,
               (SELECT count(*)::integer FROM ai.document_versions dv
                WHERE dv.document_id = d.id) AS version_count,
               (SELECT count(*)::integer FROM ai.chunks c
                WHERE c.document_id = d.id) AS chunk_count
        FROM ai.documents d
        JOIN ai.document_versions v
          ON v.document_id = d.id AND v.version_no = d.current_version_no
        WHERE d.id = %s
        FOR UPDATE OF d""",
        (document_id,),
    )
    row = await cursor.fetchone()
    if not row:
        raise LookupError("文档不存在")
    return row


async def list_documents(
    pool: AsyncConnectionPool,
    *,
    keyword: str = "",
    status: str = "",
    department: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """按关键字、状态和部门筛选文档，返回分页结果及部门选项。"""
    safe_page = max(1, page)
    safe_size = max(1, min(page_size, 100))
    normalized_status = status.strip().lower()
    if normalized_status and normalized_status not in DOCUMENT_STATUSES:
        raise ValueError("status 参数不合法")
    conditions = ["1 = 1"]
    params: list[Any] = []
    if keyword.strip():
        like = f"%{keyword.strip()}%"
        conditions.append(
            "(d.filename ILIKE %s OR COALESCE(d.meta->>'title', '') ILIKE %s "
            "OR d.department ILIKE %s)"
        )
        params.extend([like, like, like])
    if department.strip():
        conditions.append("d.department = %s")
        params.append(department.strip())
    if normalized_status == "published":
        conditions.append(
            "d.status = 'published' AND (d.expires_at IS NULL OR d.expires_at > now())"
        )
    elif normalized_status == "expired":
        conditions.append(
            "(d.status = 'expired' OR "
            "(d.status = 'published' AND d.expires_at IS NOT NULL AND d.expires_at <= now()))"
        )
    elif normalized_status:
        conditions.append("d.status = %s")
        params.append(normalized_status)
    where_sql = " AND ".join(conditions)
    async with pool.connection() as connection:
        cursor = await connection.execute(
            f"""SELECT count(*)::integer AS total
            FROM ai.documents d
            WHERE {where_sql}""",
            tuple(params),
        )
        total = int((await cursor.fetchone())["total"])
        cursor = await connection.execute(
            f"""SELECT d.*,
                CASE
                    WHEN d.status = 'published'
                     AND d.expires_at IS NOT NULL
                     AND d.expires_at <= now() THEN 'expired'
                    ELSE d.status
                END AS effective_status,
                (SELECT count(*)::integer FROM ai.document_versions v
                 WHERE v.document_id = d.id) AS version_count,
                (SELECT count(*)::integer FROM ai.chunks c
                 WHERE c.document_id = d.id) AS chunk_count
            FROM ai.documents d
            WHERE {where_sql}
            ORDER BY d.updated_at DESC, d.created_at DESC
            LIMIT %s OFFSET %s""",
            (*params, safe_size, (safe_page - 1) * safe_size),
        )
        rows = await cursor.fetchall()
        cursor = await connection.execute(
            """SELECT DISTINCT department
            FROM ai.documents
            WHERE department <> ''
            ORDER BY department"""
        )
        departments = [str(row["department"]) for row in await cursor.fetchall()]
    return {
        "items": [_serialize_document(row) for row in rows],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "departments": departments,
    }


async def _versions_for_connection(
    connection,
    document_id: UUID,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """读取文档版本历史，默认按版本号倒序。"""
    limit_sql = "LIMIT %s" if limit else ""
    params: tuple[Any, ...] = (document_id, limit) if limit else (document_id,)
    cursor = await connection.execute(
        f"""SELECT v.*, vp.version_no AS source_version_no,
                  length(v.content)::integer AS content_length,
                  (SELECT count(*)::integer FROM ai.document_version_chunks vc
                   WHERE vc.version_id = v.id) AS chunk_count
            FROM ai.document_versions v
            LEFT JOIN ai.document_versions vp ON vp.id = v.source_version_id
            WHERE v.document_id = %s
            ORDER BY v.version_no DESC
            {limit_sql}""",
        params,
    )
    return [_serialize_version(row) for row in await cursor.fetchall()]


async def _chunks_for_connection(
    connection,
    document_id: UUID,
    version_no: int,
    *,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """读取指定版本快照的切块预览，不返回向量列。"""
    cursor = await connection.execute(
        """SELECT id FROM ai.document_versions
        WHERE document_id = %s AND version_no = %s""",
        (document_id, version_no),
    )
    version = await cursor.fetchone()
    if not version:
        raise LookupError("指定版本不存在")
    cursor = await connection.execute(
        """SELECT count(*)::integer AS total
        FROM ai.document_version_chunks WHERE version_id = %s""",
        (version["id"],),
    )
    total = int((await cursor.fetchone())["total"])
    cursor = await connection.execute(
        """SELECT chunk_index, content, meta
        FROM ai.document_version_chunks
        WHERE version_id = %s
        ORDER BY chunk_index
        LIMIT %s OFFSET %s""",
        (version["id"], max(1, min(limit, 200)), max(0, offset)),
    )
    rows = await cursor.fetchall()
    return [_serialize_chunk(row) for row in rows], total


async def get_document_detail(pool: AsyncConnectionPool, document_id: str) -> dict[str, Any]:
    """返回管理详情：当前正文、版本历史摘要和当前版本的前 50 个切块。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        cursor = await connection.execute(
            """SELECT d.*,
                CASE
                    WHEN d.status = 'published'
                     AND d.expires_at IS NOT NULL
                     AND d.expires_at <= now() THEN 'expired'
                    ELSE d.status
                END AS effective_status,
                v.content,
                v.chunk_size,
                v.overlap,
                v.meta AS version_meta,
                (SELECT count(*)::integer FROM ai.document_versions dv
                 WHERE dv.document_id = d.id) AS version_count,
                (SELECT count(*)::integer FROM ai.chunks c
                 WHERE c.document_id = d.id) AS chunk_count
            FROM ai.documents d
            LEFT JOIN ai.document_versions v
              ON v.document_id = d.id AND v.version_no = d.current_version_no
            WHERE d.id = %s""",
            (doc_uuid,),
        )
        row = await cursor.fetchone()
        if not row:
            raise LookupError("文档不存在")
        versions = await _versions_for_connection(connection, doc_uuid)
        chunks, _ = await _chunks_for_connection(
            connection,
            doc_uuid,
            int(row["current_version_no"]),
            limit=50,
        )
        cursor = await connection.execute(
            """SELECT id, version_no, action, from_status, to_status, actor_id,
                      actor_name, detail, created_at
            FROM ai.document_events
            WHERE document_id = %s
            ORDER BY created_at DESC
            LIMIT 50""",
            (doc_uuid,),
        )
        events = await cursor.fetchall()
    result = _serialize_document(row)
    result.update(
        {
            "content": str(row.get("content") or ""),
            "versions": versions,
            "chunks": chunks,
            "chunks_total": int(row.get("chunk_count") or 0),
            "events": [
                {
                    "id": str(event["id"]),
                    "version_no": int(event["version_no"]),
                    "action": str(event["action"]),
                    "from_status": str(event["from_status"]),
                    "to_status": str(event["to_status"]),
                    "actor_id": str(event["actor_id"]),
                    "actor_name": str(event["actor_name"]),
                    "detail": event.get("detail") or {},
                    "created_at": event["created_at"],
                }
                for event in events
            ],
        }
    )
    return result


async def list_document_versions(
    pool: AsyncConnectionPool,
    document_id: str,
) -> list[dict[str, Any]]:
    """单独提供版本历史列表，供详情抽屉和回滚选择使用。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "SELECT 1 FROM ai.documents WHERE id = %s",
            (doc_uuid,),
        )
        if not await cursor.fetchone():
            raise LookupError("文档不存在")
        return await _versions_for_connection(connection, doc_uuid)


async def list_document_chunks(
    pool: AsyncConnectionPool,
    document_id: str,
    *,
    version_no: int | None = None,
    offset: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    """分页查看指定版本切块；不传版本号时读取当前工作版本。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "SELECT current_version_no FROM ai.documents WHERE id = %s",
            (doc_uuid,),
        )
        document = await cursor.fetchone()
        if not document:
            raise LookupError("文档不存在")
        target_version = version_no or int(document["current_version_no"])
        chunks, total = await _chunks_for_connection(
            connection,
            doc_uuid,
            target_version,
            offset=offset,
            limit=limit,
        )
    return {
        "version_no": target_version,
        "items": chunks,
        "total": total,
        "offset": max(0, offset),
        "limit": max(1, min(limit, 200)),
    }


async def create_document(
    pool: AsyncConnectionPool,
    provider: EmbeddingProvider,
    *,
    filename: str,
    content_type: str,
    content: str,
    actor: dict[str, str],
    chunk_size: int,
    overlap: int,
    meta: dict[str, Any] | None = None,
    department: str = "",
    visibility_scope: str = "all",
    visibility_roles: list[str] | None = None,
    visibility_departments: list[str] | None = None,
    effective_from: str | datetime | None = None,
    expires_at: str | datetime | None = None,
    legacy_version: str = "",
    initial_status: str = "draft",
) -> dict[str, Any]:
    """创建文档和首个版本快照；旧版上传可直接以 published 初始化。"""
    if not content.strip():
        raise ValueError("文档正文不能为空")
    if initial_status not in {"draft", "published"}:
        raise ValueError("新建文档仅支持 draft 或 published 初始状态")
    cleaned_name = filename.strip()
    if not cleaned_name:
        raise ValueError("文件名不能为空")
    chunks = _split_with_limit(content, chunk_size, overlap)
    vectors = await _embed_chunks(provider, chunks)
    scope, roles, departments = normalize_visibility(
        visibility_scope, visibility_roles, visibility_departments
    )
    effective = parse_optional_timestamp(effective_from, field_name="effective_from")
    expires = parse_optional_timestamp(expires_at, field_name="expires_at")
    if effective and expires and expires <= effective:
        raise ValueError("expires_at 必须晚于 effective_from")
    version_meta = _version_meta(
        meta,
        chunk_size=chunk_size,
        overlap=overlap,
        department=department.strip(),
        visibility_scope=scope,
        visibility_roles=roles,
        visibility_departments=departments,
        effective_from=effective,
        expires_at=expires,
        legacy_version=legacy_version,
    )
    doc_meta = _document_meta(version_meta, content, legacy_version)
    signature = reindex_signature(
        content,
        chunk_size,
        overlap,
        provider.identity,
        len(vectors[0]) if vectors else 0,
    )
    document_id = uuid4()
    version_id = uuid4()
    label = actor_label(actor)
    now = datetime.now(timezone.utc)
    published = initial_status == "published"
    async with pool.connection() as connection:
        async with connection.transaction():
            await connection.execute(
                """INSERT INTO ai.documents
                (id, filename, content_type, embedding_provider, meta, status,
                 review_decision, visibility_scope, visibility_roles,
                 visibility_departments, department, effective_from, expires_at,
                 current_version_no, created_by, updated_by, reviewed_by,
                 reviewed_at, published_by, published_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s)""",
                (
                    document_id,
                    cleaned_name,
                    content_type,
                    provider.identity,
                    Jsonb(doc_meta),
                    initial_status,
                    "approved" if published else "",
                    scope,
                    roles,
                    departments,
                    department.strip(),
                    effective,
                    expires,
                    1,
                    label,
                    label,
                    label if published else "",
                    now if published else None,
                    label if published else "",
                    now if published else None,
                ),
            )
            await connection.execute(
                """INSERT INTO ai.document_versions
                (id, document_id, version_no, filename, content_type, content,
                 chunk_size, overlap, embedding_provider, meta, action,
                 lifecycle_status, source_version_id, reviewed_by, reviewed_at,
                 published_by, published_at, created_by, audit, reindex_signature)
                VALUES (%s, %s, 1, %s, %s, %s, %s, %s, %s, %s, 'create', %s,
                        NULL, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    version_id,
                    document_id,
                    cleaned_name,
                    content_type,
                    content,
                    chunk_size,
                    overlap,
                    provider.identity,
                    Jsonb(version_meta),
                    initial_status,
                    label if published else "",
                    now if published else None,
                    label if published else "",
                    now if published else None,
                    label,
                    Jsonb(actor_audit(actor, legacy_version=legacy_version)),
                    signature,
                ),
            )
            await _insert_snapshot_chunks(connection, version_id, chunks, vectors)
            await _replace_live_chunks(connection, document_id, chunks, vectors)
            await _record_event(
                connection,
                document_id=document_id,
                version_no=1,
                action="created",
                from_status="",
                to_status=initial_status,
                actor=actor,
                detail={"filename": cleaned_name, "legacy_version": legacy_version},
            )
    return await get_document_detail(pool, str(document_id))


async def edit_document(
    pool: AsyncConnectionPool,
    provider: EmbeddingProvider,
    document_id: str,
    *,
    actor: dict[str, str],
    filename: str | None = None,
    content_type: str | None = None,
    content: str | None = None,
    chunk_size: int | None = None,
    overlap: int | None = None,
    meta: dict[str, Any] | None = None,
    department: str | None = None,
    visibility_scope: str | None = None,
    visibility_roles: list[str] | None = None,
    visibility_departments: list[str] | None = None,
    effective_from: Any = UNSET,
    expires_at: Any = UNSET,
) -> dict[str, Any]:
    """编辑文档并生成新草稿版本；既有已发布版本保持不可变。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        async with connection.transaction():
            row = await _fetch_locked_document(connection, doc_uuid)
            current_status = effective_document_status(row)
            validate_transition(current_status, "edit")
            current_content = str(row["content"] or "")
            next_content = current_content if content is None else content
            if not next_content.strip():
                raise ValueError("文档正文不能为空")
            next_chunk_size = int(chunk_size if chunk_size is not None else row["chunk_size"])
            next_overlap = int(overlap if overlap is not None else row["overlap"])
            _validate_chunking(next_chunk_size, next_overlap)
            next_filename = (filename or str(row["filename"])).strip()
            if not next_filename:
                raise ValueError("文件名不能为空")
            next_content_type = content_type or str(row["content_type"])
            next_scope = (
                str(row.get("visibility_scope") or "all")
                if visibility_scope is None
                else visibility_scope
            )
            next_roles = (
                list(row.get("visibility_roles") or [])
                if visibility_roles is None
                else visibility_roles
            )
            next_departments = (
                list(row.get("visibility_departments") or [])
                if visibility_departments is None
                else visibility_departments
            )
            scope, roles, departments = normalize_visibility(
                next_scope, next_roles, next_departments
            )
            next_department = (
                str(row.get("department") or "")
                if department is None
                else department.strip()
            )
            next_effective = (
                row.get("effective_from")
                if effective_from is UNSET
                else parse_optional_timestamp(effective_from, field_name="effective_from")
            )
            next_expires = (
                row.get("expires_at")
                if expires_at is UNSET
                else parse_optional_timestamp(expires_at, field_name="expires_at")
            )
            if next_effective and next_expires and next_expires <= next_effective:
                raise ValueError("expires_at 必须晚于 effective_from")

            content_changed = next_content != current_content
            chunking_changed = (
                next_chunk_size != int(row["chunk_size"])
                or next_overlap != int(row["overlap"])
            )
            if content_changed or chunking_changed:
                chunks = _split_with_limit(next_content, next_chunk_size, next_overlap)
                vectors = await _embed_chunks(provider, chunks)
                signature = reindex_signature(
                    next_content,
                    next_chunk_size,
                    next_overlap,
                    provider.identity,
                    len(vectors[0]) if vectors else 0,
                )
                reuse_snapshot = False
            else:
                chunks = []
                vectors = []
                signature = reindex_signature(
                    next_content,
                    next_chunk_size,
                    next_overlap,
                    str(row["embedding_provider"]),
                    provider_dimension_hint(provider),
                )
                reuse_snapshot = True

            base_meta = dict(row.get("meta") or {})
            if meta is not None:
                base_meta.update(meta)
            version_meta = _version_meta(
                base_meta,
                chunk_size=next_chunk_size,
                overlap=next_overlap,
                department=next_department,
                visibility_scope=scope,
                visibility_roles=roles,
                visibility_departments=departments,
                effective_from=next_effective,
                expires_at=next_expires,
            )
            doc_meta = _document_meta(version_meta, next_content)
            version_no = int(row["current_version_no"]) + 1
            version_id = uuid4()
            label = actor_label(actor)
            if reuse_snapshot:
                await connection.execute(
                    """INSERT INTO ai.document_versions
                    (id, document_id, version_no, filename, content_type, content,
                     chunk_size, overlap, embedding_provider, meta, action,
                     lifecycle_status, source_version_id, created_by, audit,
                     reindex_signature)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'edit',
                            'draft', %s, %s, %s, %s)""",
                    (
                        version_id,
                        doc_uuid,
                        version_no,
                        next_filename,
                        next_content_type,
                        next_content,
                        next_chunk_size,
                        next_overlap,
                        str(row["embedding_provider"]),
                        Jsonb(version_meta),
                        row["current_version_id"],
                        label,
                        Jsonb(
                            actor_audit(
                                actor,
                                source_version_no=int(row["current_version_no"]),
                                metadata_only=True,
                            )
                        ),
                        row.get("reindex_signature"),
                    ),
                )
                await _copy_version_chunks(
                    connection,
                    row["current_version_id"],
                    version_id,
                )
            else:
                await _insert_version(
                    connection,
                    document_id=doc_uuid,
                    version_no=version_no,
                    filename=next_filename,
                    content_type=next_content_type,
                    content=next_content,
                    chunk_size=next_chunk_size,
                    overlap=next_overlap,
                    embedding_provider=provider.identity,
                    meta=version_meta,
                    action="edit",
                    lifecycle_status="draft",
                    source_version_id=row["current_version_id"],
                    reviewed_by="",
                    reviewed_at=None,
                    published_by="",
                    published_at=None,
                    created_by=label,
                    audit=actor_audit(
                        actor,
                        source_version_no=int(row["current_version_no"]),
                    ),
                    signature=signature,
                )
                await _insert_snapshot_chunks(connection, version_id, chunks, vectors)
            if content_changed or chunking_changed:
                await _replace_live_chunks(connection, doc_uuid, chunks, vectors)
            else:
                await connection.execute(
                    "DELETE FROM ai.chunks WHERE document_id = %s",
                    (doc_uuid,),
                )
                await connection.execute(
                    """INSERT INTO ai.chunks
                    (id, document_id, chunk_index, content, embedding, meta)
                    SELECT gen_random_uuid(), %s, chunk_index, content, embedding, meta
                    FROM ai.document_version_chunks WHERE version_id = %s""",
                    (doc_uuid, version_id),
                )
            await connection.execute(
                """UPDATE ai.documents SET
                    filename = %s,
                    content_type = %s,
                    embedding_provider = %s,
                    meta = %s,
                    status = 'draft',
                    review_decision = '',
                    visibility_scope = %s,
                    visibility_roles = %s,
                    visibility_departments = %s,
                    department = %s,
                    effective_from = %s,
                    expires_at = %s,
                    current_version_no = %s,
                    reviewed_by = '',
                    reviewed_at = NULL,
                    published_by = '',
                    published_at = NULL,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s""",
                (
                    next_filename,
                    next_content_type,
                    provider.identity if not reuse_snapshot else str(row["embedding_provider"]),
                    Jsonb(doc_meta),
                    scope,
                    roles,
                    departments,
                    next_department,
                    next_effective,
                    next_expires,
                    version_no,
                    label,
                    doc_uuid,
                ),
            )
            await _record_event(
                connection,
                document_id=doc_uuid,
                version_no=version_no,
                action="edited",
                from_status=current_status,
                to_status="draft",
                actor=actor,
                detail={
                    "source_version_no": int(row["current_version_no"]),
                    "metadata_only": reuse_snapshot,
                },
            )
    return await get_document_detail(pool, document_id)


def provider_dimension_hint(provider: EmbeddingProvider) -> int:
    """只读提供方维度提示；旧版本复用时不实际调用远程向量接口。"""
    dimension = getattr(provider, "dimension", None)
    return int(dimension) if dimension is not None else 0


async def submit_document(
    pool: AsyncConnectionPool,
    document_id: str,
    *,
    actor: dict[str, str],
) -> dict[str, Any]:
    """把草稿提交审核，清空上一轮审核结论与审核人。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        async with connection.transaction():
            row = await _fetch_locked_document(connection, doc_uuid)
            current_status = effective_document_status(row)
            target = validate_transition(current_status, "submit")
            label = actor_label(actor)
            await connection.execute(
                """UPDATE ai.documents SET
                    status = %s,
                    review_decision = '',
                    reviewed_by = '',
                    reviewed_at = NULL,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s""",
                (target, label, doc_uuid),
            )
            await _record_event(
                connection,
                document_id=doc_uuid,
                version_no=int(row["current_version_no"]),
                action="submitted",
                from_status=current_status,
                to_status=target,
                actor=actor,
            )
    return await get_document_detail(pool, document_id)


async def review_document(
    pool: AsyncConnectionPool,
    document_id: str,
    *,
    decision: str,
    comment: str = "",
    actor: dict[str, str],
) -> dict[str, Any]:
    """审核待审文档；通过后等待发布，驳回后回到草稿。"""
    normalized = decision.strip().lower()
    if normalized not in {"approved", "rejected"}:
        raise ValueError("decision 只支持 approved 或 rejected")
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        async with connection.transaction():
            row = await _fetch_locked_document(connection, doc_uuid)
            current_status = effective_document_status(row)
            target = validate_transition(
                current_status,
                "approve" if normalized == "approved" else "reject",
            )
            label = actor_label(actor)
            await connection.execute(
                """UPDATE ai.documents SET
                    status = %s,
                    review_decision = %s,
                    reviewed_by = %s,
                    reviewed_at = now(),
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s""",
                (target, normalized, label, label, doc_uuid),
            )
            await _record_event(
                connection,
                document_id=doc_uuid,
                version_no=int(row["current_version_no"]),
                action=normalized,
                from_status=current_status,
                to_status=target,
                actor=actor,
                detail={"comment": comment.strip()},
            )
    return await get_document_detail(pool, document_id)


async def publish_document(
    pool: AsyncConnectionPool,
    document_id: str,
    *,
    actor: dict[str, str],
) -> dict[str, Any]:
    """发布已审核通过的版本，并生成带审核人、发布时间的新快照。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        async with connection.transaction():
            row = await _fetch_locked_document(connection, doc_uuid)
            current_status = effective_document_status(row)
            target = validate_transition(
                current_status,
                "publish",
                review_decision=str(row.get("review_decision") or ""),
            )
            version_no = int(row["current_version_no"]) + 1
            label = actor_label(actor)
            now = datetime.now(timezone.utc)
            version_meta = dict(row.get("version_meta") or {})
            cursor = await connection.execute(
                """SELECT detail FROM ai.document_events
                WHERE document_id = %s AND version_no = %s AND action = 'approved'
                ORDER BY created_at DESC LIMIT 1""",
                (doc_uuid, int(row["current_version_no"])),
            )
            review_event = await cursor.fetchone()
            review_comment = str(
                (review_event or {}).get("detail", {}).get("comment") or ""
            )
            audit = actor_audit(
                actor,
                source_version_no=int(row["current_version_no"]),
                review_comment=review_comment,
            )
            new_version_id = await _insert_version(
                connection,
                document_id=doc_uuid,
                version_no=version_no,
                filename=str(row["filename"]),
                content_type=str(row["content_type"]),
                content=str(row["content"]),
                chunk_size=int(row["chunk_size"]),
                overlap=int(row["overlap"]),
                embedding_provider=str(row["embedding_provider"]),
                meta=version_meta,
                action="publish",
                lifecycle_status=target,
                source_version_id=row["current_version_id"],
                reviewed_by=str(row.get("reviewed_by") or label),
                reviewed_at=row.get("reviewed_at") or now,
                published_by=label,
                published_at=now,
                created_by=label,
                audit=audit,
                signature=row.get("reindex_signature"),
            )
            await _copy_version_chunks(
                connection,
                row["current_version_id"],
                new_version_id,
                live_document_id=doc_uuid,
            )
            await connection.execute(
                """UPDATE ai.documents SET
                    status = 'published',
                    current_version_no = %s,
                    published_by = %s,
                    published_at = %s,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s""",
                (version_no, label, now, label, doc_uuid),
            )
            await _record_event(
                connection,
                document_id=doc_uuid,
                version_no=version_no,
                action="published",
                from_status=current_status,
                to_status="published",
                actor=actor,
                detail={
                    "source_version_no": int(row["current_version_no"]),
                    "reviewed_by": str(row.get("reviewed_by") or ""),
                },
            )
    return await get_document_detail(pool, document_id)


async def archive_document(
    pool: AsyncConnectionPool,
    document_id: str,
    *,
    actor: dict[str, str],
) -> dict[str, Any]:
    """归档文档但不删除历史版本与快照，归档后默认不参与检索。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        async with connection.transaction():
            row = await _fetch_locked_document(connection, doc_uuid)
            current_status = effective_document_status(row)
            target = validate_transition(current_status, "archive")
            label = actor_label(actor)
            await connection.execute(
                """UPDATE ai.documents SET
                    status = %s,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s""",
                (target, label, doc_uuid),
            )
            await _record_event(
                connection,
                document_id=doc_uuid,
                version_no=int(row["current_version_no"]),
                action="archived",
                from_status=current_status,
                to_status=target,
                actor=actor,
            )
    return await get_document_detail(pool, document_id)


def _restore_value(meta: dict[str, Any], key: str, default: Any) -> Any:
    """从版本元数据读取回滚值，缺失时沿用文档当前配置。"""
    return meta[key] if key in meta else default


async def rollback_document(
    pool: AsyncConnectionPool,
    document_id: str,
    *,
    version_no: int,
    actor: dict[str, str],
    reason: str = "",
) -> dict[str, Any]:
    """回滚到指定历史版本，生成带审计记录的新发布版本且不删除历史。"""
    doc_uuid = _parse_uuid(document_id)
    async with pool.connection() as connection:
        async with connection.transaction():
            row = await _fetch_locked_document(connection, doc_uuid)
            current_status = effective_document_status(row)
            target_status = validate_transition(current_status, "rollback")
            cursor = await connection.execute(
                """SELECT *, length(content)::integer AS content_length
                FROM ai.document_versions
                WHERE document_id = %s AND version_no = %s""",
                (doc_uuid, version_no),
            )
            target = await cursor.fetchone()
            if not target:
                raise LookupError("指定版本不存在")
            target_meta = dict(target.get("meta") or {})
            next_effective = parse_optional_timestamp(
                target_meta.get("effective_from") or None,
                field_name="effective_from",
            )
            next_expires = parse_optional_timestamp(
                target_meta.get("expires_at") or None,
                field_name="expires_at",
            )
            scope, roles, departments = normalize_visibility(
                str(target_meta.get("visibility_scope") or "all"),
                list(target_meta.get("visibility_roles") or []),
                list(target_meta.get("visibility_departments") or []),
            )
            department = str(
                _restore_value(
                    target_meta,
                    "department",
                    str(row.get("department") or ""),
                )
            )
            version_meta = _version_meta(
                target_meta,
                chunk_size=int(target["chunk_size"]),
                overlap=int(target["overlap"]),
                department=department,
                visibility_scope=scope,
                visibility_roles=roles,
                visibility_departments=departments,
                effective_from=next_effective,
                expires_at=next_expires,
            )
            new_version_no = int(row["current_version_no"]) + 1
            label = actor_label(actor)
            now = datetime.now(timezone.utc)
            new_version_id = await _insert_version(
                connection,
                document_id=doc_uuid,
                version_no=new_version_no,
                filename=str(target["filename"]),
                content_type=str(target["content_type"]),
                content=str(target["content"]),
                chunk_size=int(target["chunk_size"]),
                overlap=int(target["overlap"]),
                embedding_provider=str(target["embedding_provider"]),
                meta=version_meta,
                action="rollback",
                lifecycle_status=target_status,
                source_version_id=target["id"],
                reviewed_by=label,
                reviewed_at=now,
                published_by=label,
                published_at=now,
                created_by=label,
                audit=actor_audit(
                    actor,
                    target_version_no=version_no,
                    target_action=str(target["action"]),
                    reason=reason.strip(),
                ),
                signature=target.get("reindex_signature"),
            )
            await _copy_version_chunks(
                connection,
                target["id"],
                new_version_id,
                live_document_id=doc_uuid,
            )
            doc_meta = dict(version_meta)
            doc_meta["content_sha256"] = _content_sha256(str(target["content"]))
            await connection.execute(
                """UPDATE ai.documents SET
                    filename = %s,
                    content_type = %s,
                    embedding_provider = %s,
                    meta = %s,
                    status = 'published',
                    review_decision = 'approved',
                    visibility_scope = %s,
                    visibility_roles = %s,
                    visibility_departments = %s,
                    department = %s,
                    effective_from = %s,
                    expires_at = %s,
                    current_version_no = %s,
                    reviewed_by = %s,
                    reviewed_at = %s,
                    published_by = %s,
                    published_at = %s,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s""",
                (
                    str(target["filename"]),
                    str(target["content_type"]),
                    str(target["embedding_provider"]),
                    Jsonb(doc_meta),
                    scope,
                    roles,
                    departments,
                    department,
                    next_effective,
                    next_expires,
                    new_version_no,
                    label,
                    now,
                    label,
                    now,
                    label,
                    doc_uuid,
                ),
            )
            await _record_event(
                connection,
                document_id=doc_uuid,
                version_no=new_version_no,
                action="rollback",
                from_status=current_status,
                to_status="published",
                actor=actor,
                detail={"target_version_no": version_no, "reason": reason.strip()},
            )
    return await get_document_detail(pool, document_id)


async def reindex_document(
    pool: AsyncConnectionPool,
    provider: EmbeddingProvider,
    document_id: str,
    *,
    actor: dict[str, str],
    chunk_size: int | None = None,
    overlap: int | None = None,
    embedding_dim: int = 0,
) -> dict[str, Any]:
    """按当前向量空间重新切分并重嵌入；相同指纹再次触发时保持幂等。"""
    doc_uuid = _parse_uuid(document_id)
    dimension = embedding_dim or provider_dimension_hint(provider)
    async with pool.connection() as connection:
        async with connection.transaction():
            row = await _fetch_locked_document(connection, doc_uuid)
            current_status = effective_document_status(row)
            validate_transition(current_status, "reindex")
            content = str(row["content"] or "")
            next_chunk_size = int(chunk_size if chunk_size is not None else row["chunk_size"])
            next_overlap = int(overlap if overlap is not None else row["overlap"])
            chunks = _split_with_limit(content, next_chunk_size, next_overlap)
            signature = reindex_signature(
                content,
                next_chunk_size,
                next_overlap,
                provider.identity,
                dimension,
            )
            cursor = await connection.execute(
                """SELECT count(*)::integer AS total
                FROM ai.document_version_chunks WHERE version_id = %s""",
                (row["current_version_id"],),
            )
            snapshot_count = int((await cursor.fetchone())["total"])
            if (
                row.get("reindex_signature") == signature
                and snapshot_count == len(chunks)
                and int(row.get("chunk_count") or 0) == len(chunks)
            ):
                return {
                    "reindexed": False,
                    "version_no": int(row["current_version_no"]),
                    "chunk_count": len(chunks),
                    "embedding_provider": provider.identity,
                    "message": "当前版本已使用相同内容、切块参数与向量空间，无需重复重建",
                }
            vectors = await _embed_chunks(provider, chunks)
            new_version_no = int(row["current_version_no"]) + 1
            label = actor_label(actor)
            version_meta = _version_meta(
                dict(row.get("version_meta") or {}),
                chunk_size=next_chunk_size,
                overlap=next_overlap,
                department=str(row.get("department") or ""),
                visibility_scope=str(row.get("visibility_scope") or "all"),
                visibility_roles=list(row.get("visibility_roles") or []),
                visibility_departments=list(row.get("visibility_departments") or []),
                effective_from=row.get("effective_from"),
                expires_at=row.get("expires_at"),
            )
            doc_meta = _document_meta(version_meta, content)
            new_version_id = await _insert_version(
                connection,
                document_id=doc_uuid,
                version_no=new_version_no,
                filename=str(row["filename"]),
                content_type=str(row["content_type"]),
                content=content,
                chunk_size=next_chunk_size,
                overlap=next_overlap,
                embedding_provider=provider.identity,
                meta=version_meta,
                action="reindex",
                lifecycle_status=current_status,
                source_version_id=row["current_version_id"],
                reviewed_by=str(row.get("reviewed_by") or ""),
                reviewed_at=row.get("reviewed_at"),
                published_by=str(row.get("published_by") or ""),
                published_at=row.get("published_at"),
                created_by=label,
                audit=actor_audit(
                    actor,
                    source_version_no=int(row["current_version_no"]),
                    embedding_provider=provider.identity,
                    embedding_dim=dimension,
                ),
                signature=signature,
            )
            await _insert_snapshot_chunks(connection, new_version_id, chunks, vectors)
            await _replace_live_chunks(connection, doc_uuid, chunks, vectors)
            await connection.execute(
                """UPDATE ai.documents SET
                    embedding_provider = %s,
                    meta = %s,
                    current_version_no = %s,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s""",
                (
                    provider.identity,
                    Jsonb(doc_meta),
                    new_version_no,
                    label,
                    doc_uuid,
                ),
            )
            await _record_event(
                connection,
                document_id=doc_uuid,
                version_no=new_version_no,
                action="reindexed",
                from_status=current_status,
                to_status=current_status,
                actor=actor,
                detail={
                    "chunk_size": next_chunk_size,
                    "overlap": next_overlap,
                    "embedding_provider": provider.identity,
                },
            )
    return {
        "reindexed": True,
        "version_no": new_version_no,
        "chunk_count": len(chunks),
        "embedding_provider": provider.identity,
        "message": "已生成新的重建索引版本",
    }
