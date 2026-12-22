"""文档解析与事务持久化，不触及 public 采购业务表。"""

import logging
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pypdf import PdfReader

from app.services.embedding import EmbeddingProvider

logger = logging.getLogger(__name__)

# 词法召回的最低相似度，避免只靠一两个相同字符的片段进入提示词。
LEXICAL_MIN_SIMILARITY = 0.15


def extract_text(filename: str, data: bytes) -> str:
    """文本严格按 UTF-8 读取；PDF 仅提取文字层，扫描件留待 OCR。"""
    suffix = Path(filename).suffix.lower()
    if suffix not in {".md", ".txt", ".pdf"}:
        raise ValueError("仅支持 md、txt、pdf 文件")
    if suffix == ".pdf":
        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise ValueError("暂不支持加密 PDF")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as error:
            raise ValueError("PDF 无法解析，请上传未加密且含文字层的 PDF") from error
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("文本文件必须使用 UTF-8 编码") from error
    text = text.replace("\x00", "").strip()
    if not text:
        raise ValueError("文件没有可提取的文字；扫描 PDF 需要先执行 OCR")
    return text


def split_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    """按字符窗口切分，尾部不重复生成完全包含于前一块的片段。"""
    if overlap < 0 or chunk_size <= overlap:
        raise ValueError("overlap 必须非负且小于 chunk_size")
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        content = text[start:end].strip()
        if content:
            chunks.append(content)
        if end == len(text):
            break
        start += chunk_size - overlap
    return chunks


def vector_literal(vector: list[float]) -> str:
    """使用参数绑定传递向量文本，SQL 中不拼接用户内容。"""
    return "[" + ",".join(str(value) for value in vector) + "]"


async def save_document(
    pool: AsyncConnectionPool,
    provider: EmbeddingProvider,
    filename: str,
    content_type: str,
    chunks: list[str],
    chunk_size: int,
    overlap: int,
    meta: dict | None = None,
) -> dict:
    """先批量生成向量，再单事务写入，失败时不遗留半份文档。"""
    vectors = []
    for start in range(0, len(chunks), 32):
        vectors.extend(await provider.embed(chunks[start : start + 32]))
    document_id = uuid4()
    # 调用方可补充版本、生效日期与文件摘要，用于检索时过滤与审计。
    document_meta = {"chunk_size": chunk_size, "overlap": overlap, **(meta or {})}
    async with pool.connection() as connection:
        await connection.execute(
            """INSERT INTO ai.documents (id, filename, content_type, embedding_provider, meta)
            VALUES (%s, %s, %s, %s, %s)""",
            (
                document_id,
                filename,
                content_type,
                provider.identity,
                Jsonb(document_meta),
            ),
        )
        async with connection.cursor() as cursor:
            await cursor.executemany(
                """INSERT INTO ai.chunks
                (id, document_id, chunk_index, content, embedding, meta)
                VALUES (%s, %s, %s, %s, %s::public.vector, %s)""",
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
    return {
        "id": document_id,
        "filename": filename,
        "chunk_count": len(chunks),
        "embedding_provider": provider.identity,
    }


async def search_documents(
    pool: AsyncConnectionPool, provider: EmbeddingProvider, query: str, top_k: int
) -> dict:
    """在同一向量空间内做向量＋词法混合检索，按 RRF 合并后取前 top_k。"""
    vector = vector_literal((await provider.embed([query]))[0])
    limit = max(top_k * 3, 6)
    async with pool.connection() as connection:
        cursor = await connection.execute(
            """SELECT c.document_id, d.filename, c.chunk_index, c.content, c.meta,
                1 - (c.embedding <=> %s::public.vector) AS similarity,
                c.id AS chunk_id, 'vector' AS match
            FROM ai.chunks c JOIN ai.documents d ON d.id = c.document_id
            WHERE d.embedding_provider = %s
              AND (
                NULLIF(d.meta->>'effective_from', '') IS NULL
                OR (d.meta->>'effective_from')::date <= now()
              )
            ORDER BY c.embedding <=> %s::public.vector LIMIT %s""",
            (vector, provider.identity, vector, limit),
        )
        vector_hits = await cursor.fetchall()
        lexical_hits = await _lexical_hits(connection, provider.identity, query, limit)
    return {
        "embedding_provider": provider.identity,
        "hits": _merge_hits(vector_hits, lexical_hits, top_k),
    }


async def _lexical_hits(connection, identity: str, query: str, limit: int) -> list[dict]:
    """用 pg_trgm 做中文友好的词法召回；扩展不可用时静默回退向量检索。"""
    try:
        cursor = await connection.execute(
            """SELECT c.document_id, d.filename, c.chunk_index, c.content, c.meta,
                similarity(c.content, %s) AS similarity,
                c.id AS chunk_id, 'lexical' AS match
            FROM ai.chunks c JOIN ai.documents d ON d.id = c.document_id
            WHERE d.embedding_provider = %s
              AND (
                NULLIF(d.meta->>'effective_from', '') IS NULL
                OR (d.meta->>'effective_from')::date <= now()
              )
              AND c.content %% %s
            ORDER BY similarity DESC LIMIT %s""",
            (query, identity, query, limit),
        )
        return list(await cursor.fetchall())
    except Exception:
        # 扩展缺失或权限不足时只影响召回率，不应让整轮问答失败。
        logger.warning("词法检索不可用，回退纯向量检索", exc_info=True)
        return []


def _merge_hits(
    vector_hits: list[dict], lexical_hits: list[dict], top_k: int
) -> list[dict]:
    """用倒数排名融合两路候选，同一片段只保留一条并标记 hybrid。"""
    merged: dict[str, dict] = {}
    for rank, row in enumerate(vector_hits):
        item = dict(row)
        item["score"] = 1.0 / (60 + rank + 1)
        merged[str(item["chunk_id"])] = item
    for rank, row in enumerate(lexical_hits):
        item = dict(row)
        rrf = 1.0 / (60 + rank + 1)
        existing = merged.get(str(item["chunk_id"]))
        if existing is None:
            item["score"] = rrf
            merged[str(item["chunk_id"])] = item
            continue
        existing["score"] += rrf
        existing["match"] = "hybrid"
        existing["similarity"] = max(
            float(existing["similarity"]), float(item["similarity"])
        )
    hits = sorted(merged.values(), key=lambda item: item["score"], reverse=True)[:top_k]
    for hit in hits:
        hit["score"] = round(float(hit["score"]), 6)
        hit.pop("chunk_id", None)
    return hits


def merge_ranked_lists(ranked_lists: list[list[dict]], limit: int) -> list[dict]:
    """按 RRF 融合多路已排序候选，同一片段累加倒数排名分后取前 limit 条。

    多查询扩展会把每个检索式各自的混合检索结果再融合一次，复用同一套
    RRF 常数，保证单查询和多查询的排序口径一致。
    """
    merged: dict[str, dict] = {}
    for hits in ranked_lists:
        for rank, row in enumerate(hits):
            item = dict(row)
            fallback_key = f"{item.get('document_id')}:{item.get('chunk_index')}"
            key = str(item.get("chunk_id") or fallback_key)
            rrf = 1.0 / (60 + rank + 1)
            existing = merged.get(key)
            if existing is None:
                item["score"] = rrf
                item["_sources"] = {str(item.get("match") or "vector")}
                merged[key] = item
                continue
            existing["score"] += rrf
            existing["_sources"].add(str(item.get("match") or "vector"))
            existing["similarity"] = max(
                float(existing["similarity"]),
                float(item["similarity"]),
            )
    hits = sorted(merged.values(), key=lambda item: item["score"], reverse=True)[:limit]
    for hit in hits:
        sources = hit.pop("_sources", set())
        # 同一片段被向量和词法同时召回时沿用 hybrid 标记，保持前端展示语义。
        if len(sources) > 1 and "lexical" in sources:
            hit["match"] = "hybrid"
        hit["score"] = round(float(hit["score"]), 6)
        hit.pop("chunk_id", None)
    return hits
