"""显式开启的真实数据库验收，所有测试文档结束后清理。"""

import asyncio
import os
from io import BytesIO

import httpx
import psycopg
import pytest
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, NumberObject, StreamObject

from app.config import get_settings
from app.db.init import initialize

# 默认单元测试不依赖开发者机器上的数据库和运行服务。
pytestmark = pytest.mark.skipif(
    os.getenv("AI_RUN_DB_TESTS") != "1", reason="需显式开启真实数据库验收"
)


def make_pdf() -> bytes:
    """生成包含实际文字层的最小 PDF，验证正常 PDF 解析路径。"""
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    content = StreamObject()
    content.set_data(b"BT /F1 12 Tf 20 100 Td (Procurement approval guide) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(content)
    page[NameObject("/Rotate")] = NumberObject(0)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_database_initialization_upload_search_and_cleanup():
    """幂等建表后实测三种文件、搜索与失败原子性，最终只删除自身文档。"""
    initialize()
    initialize()
    settings = get_settings()
    created = []
    try:
        with httpx.Client(base_url="http://127.0.0.1:8000", timeout=20) as client:
            assert client.get("/api/ai/health").json()["db_ok"] is True
            for name, content in [
                ("ai-test.md", "采购申请审批流程与供应商报价".encode()),
                ("ai-test.txt", "采购申请审批流程与供应商报价".encode()),
                ("ai-test.pdf", make_pdf()),
            ]:
                response = client.post("/api/ai/documents", files={"file": (name, content)})
                assert response.status_code == 201, response.text
                created.append(response.json()["id"])
                assert response.json()["chunk_count"] > 0
            response = client.post("/api/ai/search", json={"query": "采购申请审批", "top_k": 3})
            assert response.status_code == 200, response.text
            hits = response.json()["hits"]
            assert hits and any(hit["document_id"] in created for hit in hits)
            assert all(-1.001 <= hit["similarity"] <= 1.001 for hit in hits)
            with psycopg.connect(settings.database_dsn) as connection:
                before = connection.execute("SELECT count(*) FROM ai.documents").fetchone()[0]
            invalid = client.post("/api/ai/documents", files={"file": ("empty.txt", b" ")})
            assert invalid.status_code == 422
            with psycopg.connect(settings.database_dsn) as connection:
                after = connection.execute("SELECT count(*) FROM ai.documents").fetchone()[0]
            assert before == after
    finally:
        with psycopg.connect(settings.database_dsn) as connection:
            for document_id in created:
                connection.execute("DELETE FROM ai.documents WHERE id = %s", (document_id,))


def test_dimension_mismatch_refuses_existing_schema(monkeypatch):
    """维度配置变更必须显式迁移，初始化不能破坏已有向量列。"""
    settings = get_settings()
    monkeypatch.setattr(
        "app.db.init.get_settings",
        lambda: settings.model_copy(
            update={"embedding_dim": 32 if settings.embedding_dim != 32 else 64}
        ),
    )
    with pytest.raises(RuntimeError, match="不符"):
        initialize()


def test_windows_launcher_uses_selector():
    """运行验收时确认当前平台可以创建 psycopg 所需事件循环。"""
    if os.name != "nt":
        pytest.skip("仅 Windows 验证")
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:

        async def check():
            """直接验证异步数据库握手，避免 health 静默降级掩盖循环问题。"""
            connection = await psycopg.AsyncConnection.connect(get_settings().database_dsn)
            await connection.close()

        runner.run(check())
