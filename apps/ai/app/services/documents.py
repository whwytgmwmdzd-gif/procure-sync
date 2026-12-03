"""文档解析与事务持久化，不触及 public 采购业务表。"""

from io import BytesIO
from pathlib import Path
from uuid import uuid4

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pypdf import PdfReader

from app.services.embedding import EmbeddingProvider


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
) -> dict:
    """先批量生成向量，再单事务写入，失败时不遗留半份文档。"""
    vectors = []
    for start in range(0, len(chunks), 32):
        vectors.extend(await provider.embed(chunks[start : start + 32]))
    document_id = uuid4()
    async with pool.connection() as connection:
        await connection.execute(
            """INSERT INTO ai.documents (id, filename, content_type, embedding_provider, meta)
            VALUES (%s, %s, %s, %s, %s)""",
            (
                document_id,
                filename,
                content_type,
                provider.identity,
                Jsonb({"chunk_size": chunk_size, "overlap": overlap}),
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
    """只检索同一向量空间，分值为 1 减余弦距离。"""
    vector = vector_literal((await provider.embed([query]))[0])
    async with pool.connection() as connection:
        cursor = await connection.execute(
            """SELECT c.document_id, d.filename, c.chunk_index, c.content, c.meta,
                1 - (c.embedding <=> %s::public.vector) AS similarity
            FROM ai.chunks c JOIN ai.documents d ON d.id = c.document_id
            WHERE d.embedding_provider = %s
            ORDER BY c.embedding <=> %s::public.vector LIMIT %s""",
            (vector, provider.identity, vector, top_k),
        )
        hits = await cursor.fetchall()
    return {"embedding_provider": provider.identity, "hits": hits}
