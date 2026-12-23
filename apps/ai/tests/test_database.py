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

from app.a2a.store import A2ATaskStore
from app.agent.graph import build_agent_graph, graph_config, resume_graph
from app.agent.runtime import build_graph_runtime
from app.config import get_settings
from app.db.connection import create_checkpoint_pool, create_pool
from app.db.init import initialize
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore
from app.services.conversations import ConversationStore
from app.services.embedding import HashEmbedding
from app.services.handoffs import HandoffStore
from app.services.memories import MemoryStore
from app.services.write_drafts import SupplierDraftStore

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


def test_a2a_task_persistence_and_event_replay():
    """A2A 表可重复初始化；任务、产物和事件在连接池间持久化并可回放。"""
    initialize()
    initialize()
    settings = get_settings()
    task_id = str(uuid4())
    context_id = str(uuid4())

    async def exercise():
        """直接验证仓储读写、事件序号与取消状态，不启动 HTTP 服务。"""
        pool = create_pool()
        async with pool:
            store = A2ATaskStore(pool)
            created = await store.create(
                task_id=task_id,
                context_id=context_id,
                user={
                    "id": "db-test-user",
                    "displayName": "数据库测试",
                    "role": "admin",
                    "department": "采购部",
                },
                skill_id="inventory-status",
                message={
                    "kind": "message",
                    "role": "user",
                    "parts": [{"kind": "text", "text": "查询库存"}],
                    "messageId": str(uuid4()),
                },
                metadata={"source": "a2a"},
            )
            assert created["id"] == task_id
            artifact = {
                "artifactId": str(uuid4()),
                "name": "工具结果",
                "parts": [{"kind": "data", "data": {"tool": "get_inventory"}}],
            }
            await store.add_artifact(task_id, artifact)
            working = await store.set_state(task_id, "working")
            assert working is not None and working["state"] == "working"
            seq = await store.add_event(
                task_id,
                "status-update",
                {"kind": "status-update", "taskId": task_id, "final": False},
            )
            assert seq > 0
            events = await store.list_events(task_id, 0)
            assert events and events[-1]["seq"] == seq
            status, canceled = await store.cancel(
                task_id,
                {
                    "kind": "message",
                    "role": "agent",
                    "parts": [{"kind": "text", "text": "已取消"}],
                    "messageId": str(uuid4()),
                },
            )
            assert status == "ok" and canceled is not None
            fetched = await store.get(task_id)
            assert fetched is not None
            assert fetched["state"] == "canceled"
            assert fetched["artifacts"][0]["artifactId"] == artifact["artifactId"]
            repeated = await store.append_user_message(
                task_id,
                {
                    "kind": "message",
                    "role": "user",
                    "parts": [{"kind": "text", "text": "继续"}],
                    "messageId": str(uuid4()),
                },
            )
            assert repeated is None

    try:
        asyncio.run(exercise())
    finally:
        with psycopg.connect(settings.database_dsn) as connection:
            connection.execute("DELETE FROM ai.a2a_tasks WHERE id = %s", (task_id,))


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


def test_supplier_write_draft_collects_then_confirms_once():
    """真实 Postgres 中分轮补全五家供应商后，只能成功确认写入一次。"""
    initialize()
    settings = get_settings()
    session_id = f"db-write-draft-{uuid4()}"
    cancel_session_id = f"db-write-draft-cancel-{uuid4()}"
    user_id = "db-write-user"

    class WriteBusiness:
        """模拟 NestJS 批量接口并记录收到的供应商。"""

        def __init__(self):
            """初始化只允许确认一次的业务写入记录。"""
            self.calls: list[dict] = []

        async def post(self, path: str, authorization: str, payload: dict):
            """只接受批量供应商路径，返回真实结构。"""
            assert path == "/suppliers/batch"
            assert authorization == "Bearer owner"
            self.calls.append(payload)
            return {
                "items": [
                    {"id": f"supplier-{index}", **item}
                    for index, item in enumerate(payload["suppliers"], start=1)
                ],
                "count": len(payload["suppliers"]),
            }

    business = WriteBusiness()

    async def exercise():
        """先空草稿再逐轮补齐，最后确认并验证不可重复写入。"""
        pool = create_pool()
        async with pool:
            store = SupplierDraftStore(pool, ttl_seconds=60)
            first = await store.upsert(session_id, user_id, 5, [])
            assert first["status"] == "collecting"
            assert len(first["missing_fields"]) == 5
            for index in range(1, 6):
                current = await store.upsert(
                    session_id,
                    user_id,
                    5,
                    [{"index": index, "code": f"SUP-{index:03d}", "name": f"供应商{index}"}],
                )
            assert current["status"] == "pending_confirm"
            assert current["question"].startswith("5 家供应商信息已齐全")
            result = await store.confirm(
                session_id,
                user_id,
                "Bearer owner",
                business,
            )
            assert result["ok"] is True
            assert result["data"]["count"] == 5
            assert len(business.calls) == 1
            assert await store.current(session_id, user_id) is None
            repeated = await store.confirm(
                session_id,
                user_id,
                "Bearer owner",
                business,
            )
            assert repeated["error"]["code"] == "draft_not_ready"
            assert len(business.calls) == 1
            await store.upsert(cancel_session_id, user_id, 1, [])
            cancelled = await store.cancel(cancel_session_id, user_id)
            assert cancelled["ok"] is True
            assert await store.current(cancel_session_id, user_id) is None
            repeated_cancel = await store.cancel(cancel_session_id, user_id)
            assert repeated_cancel["error"]["code"] == "draft_not_ready"

    try:
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(exercise())
    finally:
        with psycopg.connect(settings.database_dsn) as connection:
            connection.execute(
                "DELETE FROM ai.write_drafts WHERE session_id IN (%s, %s)",
                (session_id, cancel_session_id),
            )


def test_conversation_store_persists_lists_and_isolates_users():
    """真实数据库只允许会话所有者读取和删除，并连续保存多轮消息。"""
    initialize()
    settings = get_settings()
    owner = f"conversation-owner-{uuid4()}"
    other = f"conversation-other-{uuid4()}"

    async def exercise():
        """创建一个会话、追加两轮消息，再验证其他用户不可见。"""
        pool = create_pool()
        async with pool:
            store = ConversationStore(pool)
            conversation = await store.ensure(owner, None, "查询库存预警")
            conversation_id = str(conversation["id"])
            assert await store.append_message(
                owner, conversation_id, "user", "查询库存预警", {"kind": "chat"}
            )
            assert await store.append_message(
                owner,
                conversation_id,
                "assistant",
                "共有 3 条预警",
                {"kind": "chat", "sources": [], "warning": ""},
            )
            items = await store.list_for_user(owner)
            assert items[0]["id"] == conversation_id
            assert items[0]["message_count"] == 2
            detail = await store.get_for_user(owner, conversation_id)
            assert detail is not None
            assert [message["role"] for message in detail["messages"]] == [
                "user",
                "assistant",
            ]
            assert await store.get_for_user(other, conversation_id) is None
            assert await store.delete_for_user(other, conversation_id) is False
            assert await store.delete_for_user(owner, conversation_id) is True
            assert await store.get_for_user(owner, conversation_id) is None

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(exercise())

    with psycopg.connect(settings.database_dsn) as connection:
        connection.execute(
            "DELETE FROM ai.sessions WHERE user_id IN (%s, %s)",
            (owner, other),
        )


def test_memory_and_handoff_stores_persist_and_isolate_users():
    """真实数据库验证记忆去重、检索隔离与转人工状态流转，结束后清理临时数据。"""
    initialize()
    initialize()
    settings = get_settings()
    owner = f"memory-owner-{uuid4()}"
    other = f"memory-other-{uuid4()}"
    thread_id = f"thread-{uuid4()}"

    async def exercise():
        """写入一条记忆和一条转人工记录，逐项验证隔离、开关与恢复状态。"""
        pool = create_pool()
        async with pool:
            provider = HashEmbedding(settings.embedding_dim)
            store = MemoryStore(
                pool,
                max_content_chars=settings.memory_max_content_chars,
                max_items=20,
            )
            item = await store.create(
                owner,
                kind="preference",
                content="优先走加急审批",
                provider=provider,
            )
            duplicate = await store.create(
                owner,
                kind="preference",
                content="优先走加急审批",
                provider=provider,
            )
            assert duplicate["id"] == item["id"]
            hits = await store.search(
                owner, "加急审批", provider, top_k=3, min_similarity=-1
            )
            assert any(hit["id"] == item["id"] for hit in hits)
            assert await store.search(
                other, "加急审批", provider, top_k=3, min_similarity=-1
            ) == []
            assert await store.list(other) == []
            assert await store.delete(other, item["id"]) is False
            await store.set_enabled(owner, False)
            assert await store.search(
                owner, "加急审批", provider, top_k=3, min_similarity=-1
            ) == []

            handoffs = HandoffStore(pool)
            handoff = await handoffs.create(
                handoff_id=str(uuid4()),
                thread_id=thread_id,
                run_id=str(uuid4()),
                conversation_id="",
                user_id=owner,
                user_name="测试用户",
                user_role="user",
                department="采购部",
                reason="user_request",
                summary="需要人工确认账期",
            )
            fetched = await handoffs.get(handoff["id"])
            assert fetched is not None
            assert fetched["status"] == "waiting_human"
            assert len(await handoffs.list_for_user(owner)) == 1
            assert await handoffs.list_for_user(other) == []
            claimed = await handoffs.claim(
                handoff["id"],
                assigned_id="admin-1",
                assigned_name="客服",
                reply="已确认账期",
            )
            assert claimed is not None
            assert claimed["status"] == "resumed"
            assert await handoffs.claim(
                handoff["id"],
                assigned_id="admin-2",
                assigned_name="客服2",
                reply="重复领取",
            ) is None
            closed = await handoffs.close(handoff["id"], reply="已确认账期")
            assert closed is not None
            assert closed["status"] == "closed"
            assert any(
                item["id"] == handoff["id"]
                for item in await handoffs.list_queue(department="采购部")
            )

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(exercise())

    with psycopg.connect(settings.database_dsn) as connection:
        connection.execute(
            "DELETE FROM ai.user_memories WHERE user_id IN (%s, %s)",
            (owner, other),
        )
        connection.execute(
            "DELETE FROM ai.memory_settings WHERE user_id IN (%s, %s)",
            (owner, other),
        )
        connection.execute(
            "DELETE FROM ai.handoffs WHERE user_id IN (%s, %s)",
            (owner, other),
        )
