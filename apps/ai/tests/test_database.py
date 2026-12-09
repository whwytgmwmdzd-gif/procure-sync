"""显式开启的真实数据库验收，所有测试文档结束后清理。"""

import asyncio
import os
from io import BytesIO
from uuid import uuid4

import httpx
import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import SecretStr
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, NumberObject, StreamObject

from app.agent.graph import build_agent_graph, graph_config, resume_graph
from app.agent.runtime import build_graph_runtime
from app.config import get_settings
from app.db.connection import create_checkpoint_pool, create_pool
from app.db.init import initialize
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore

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


def test_confirmation_store_is_shared_across_instances():
    """两个实例共享连接池时，凭证只能被所属账号消费一次。"""
    initialize()
    settings = get_settings()

    async def exercise():
        """模拟两个进程共享同一张 ai.confirmations 表。"""
        pool = create_pool()
        async with pool:
            first = ConfirmationStore(ttl_seconds=60, pool=pool)
            second = ConfirmationStore(ttl_seconds=60, pool=pool)
            token, _ = await first.create(
                "test_confirmation",
                str(uuid4()),
                "Bearer owner",
                {"items": [{"materialId": "m-1"}]},
                {"title": "测试草案"},
            )
            assert await second.consume(token, "Bearer other") == ("forbidden", None)
            state, item = await second.consume(token, "Bearer owner")
            assert state == "ok" and item is not None
            assert item.payload["items"][0]["materialId"] == "m-1"
            assert await first.consume(token, "Bearer owner") == ("expired", None)
            short = ConfirmationStore(ttl_seconds=0, pool=pool)
            expired, _ = await short.create(
                "test_confirmation", str(uuid4()), "Bearer owner", {}, {}
            )
            assert await first.consume(expired, "Bearer owner") == ("expired", None)

    try:
        # Windows 默认 Proactor 事件循环不兼容 psycopg 异步连接，改用 Selector。
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(exercise())
    finally:
        with psycopg.connect(settings.database_dsn) as connection:
            connection.execute(
                "DELETE FROM ai.confirmations WHERE tool_name = 'test_confirmation'"
            )


def test_langgraph_checkpoint_persists_in_ai_schema_and_resumes():
    """真实 Postgres 检查点在连接池重建后仍能恢复人工确认。"""
    initialize()
    settings = get_settings()
    mock_settings = settings.model_copy(update={"llm_api_key": SecretStr("")})
    authorization = "Bearer " + "d" * 64
    user = {"id": "checkpoint-user", "role": "admin"}
    thread_id = f"db-checkpoint-{uuid4()}"
    confirmations = ConfirmationStore(60)

    class CheckpointBusiness:
        """提供一条低库存物料并记录确认写入。"""

        def __init__(self):
            """初始化写入记录。"""
            self.posted: list[dict] = []

        async def get(self, path: str, authorization: str, params: dict | None = None):
            """按路径返回库存或物料夹具。"""
            if path == "/inventory/summary":
                return {
                    "items": [
                        {
                            "materialId": "11111111-1111-1111-1111-111111111111",
                            "code": "MAT-001",
                            "name": "抗磨液压油",
                            "spec": "46#",
                            "unit": "桶",
                            "status": "enabled",
                            "balance": 4,
                            "safetyStock": 10,
                            "belowSafety": True,
                            "shortage": 6,
                        }
                    ]
                }
            if path.startswith("/materials/"):
                return {
                    "id": "11111111-1111-1111-1111-111111111111",
                    "code": "MAT-001",
                    "name": "抗磨液压油",
                    "unit": "桶",
                }
            raise BusinessError("not_found", "不存在", 404)

        async def post(self, path: str, authorization: str, payload: dict):
            """记录确认后的创建请求。"""
            self.posted.append(payload)
            return {
                "id": "checkpoint-request",
                "requestNo": "PR-20261209110000-001",
                "status": "draft",
            }

    business = CheckpointBusiness()

    async def exercise():
        """先跑到中断并关闭连接池，再换一个新池恢复。"""
        pool = create_checkpoint_pool()
        async with pool:
            saver = AsyncPostgresSaver(pool)
            await saver.setup()
            events = []
            async for item in stream_agent(
                mock_settings,
                None,  # type: ignore[arg-type]
                None,  # type: ignore[arg-type]
                confirmations,
                [
                    ChatMessage(
                        role="user",
                        content="抗磨液压油库存还剩多少，不够的话帮我建一条采购申请",
                    )
                ],
                [],
                authorization,
                business=business,
                user=user,
                thread_id=thread_id,
                checkpointer=saver,
            ):
                events.append(item)
            token = next(
                payload["confirmation"]["token"]
                for name, payload in events
                if name == "tool_result" and payload.get("confirmation")
            )

        token_status, pending = await confirmations.consume(token, authorization)
        assert token_status == "ok" and pending is not None

        pool = create_checkpoint_pool()
        async with pool:
            saver = AsyncPostgresSaver(pool)
            await saver.setup()
            runtime = build_graph_runtime(
                mock_settings,
                None,
                None,
                confirmations,
                authorization,
                user,
                business=business,
                thread_id=thread_id,
                pending_write=pending,
            )
            graph = build_agent_graph(saver, mock_settings)
            values = await resume_graph(
                graph,
                graph_config(thread_id, runtime),
                {"decision": "approved"},
                5,
            )
            assert values is not None
            assert values["confirmation_status"] == "confirmed"
            assert business.posted

    try:
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(exercise())
    finally:
        with psycopg.connect(settings.database_dsn) as connection:
            connection.execute(
                "DELETE FROM ai.checkpoint_writes WHERE thread_id = %s", (thread_id,)
            )
            connection.execute(
                "DELETE FROM ai.checkpoint_blobs WHERE thread_id = %s", (thread_id,)
            )
            connection.execute(
                "DELETE FROM ai.checkpoints WHERE thread_id = %s", (thread_id,)
            )
