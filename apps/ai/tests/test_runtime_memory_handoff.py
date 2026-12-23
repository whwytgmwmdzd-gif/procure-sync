"""长期语义记忆与转人工升级：不依赖真实数据库和外部模型。"""

import asyncio
import time
from typing import Any
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

from app.agent.graph import build_agent_graph, graph_config, resume_graph, stream_graph
from app.agent.runtime import build_graph_runtime
from app.config import Settings
from app.routers.api import (
    _can_access_handoff,
    _handoff_department_scope,
    _is_handoff_manager,
)
from app.schemas.api import ChatMessage
from app.services.confirmations import ConfirmationStore
from app.services.embedding import HashEmbedding
from app.services.handoffs import HandoffStore
from app.services.memories import MemoryStore
from app.services.rag import build_messages
from app.tools.handlers import ToolContext, remember_user_memory
from app.tools.models import MemoryRememberRequest

AUTH = "Bearer " + "a" * 64
USER = {
    "id": "memory-user",
    "role": "admin",
    "displayName": "测试管理员",
    "department": "采购部",
}


def make_settings() -> Settings:
    """构造不调用真实模型与数据库的配置。"""
    return Settings(
        llm_api_key=SecretStr(""),
        agent_timeout_seconds=5,
        tool_timeout_seconds=1,
    )


def test_memory_crud_isolation_switch_and_clear():
    """记忆只在本人范围内增删改查，关闭开关后不检索且自动写入被拒绝。"""

    async def exercise():
        """依次验证去重、隔离、编辑、开关、手动写入与按关键词清理。"""
        store = MemoryStore(None, max_content_chars=200, max_items=5)
        provider = HashEmbedding(16)
        first = await store.create(
            "u1", kind="preference", content="采购申请默认走加急", provider=provider
        )
        duplicate = await store.create(
            "u1", kind="preference", content="采购申请默认走加急 ", provider=provider
        )
        assert duplicate["id"] == first["id"]
        assert len(await store.list("u1")) == 1

        other = await store.create(
            "u2", kind="profile", content="负责矿用设备采购", provider=provider
        )
        assert [item["id"] for item in await store.list("u1")] == [first["id"]]
        assert [item["id"] for item in await store.list("u2")] == [other["id"]]

        hits = await store.search(
            "u1", "采购申请 加急", provider, top_k=3, min_similarity=0.0
        )
        assert hits and {hit["id"] for hit in hits} == {first["id"]}

        updated = await store.update(
            "u1",
            first["id"],
            kind="preference",
            content="采购申请默认走普通流程",
            provider=provider,
        )
        assert updated is not None
        assert updated["content"] == "采购申请默认走普通流程"
        assert await store.update(
            "u2", first["id"], kind=None, content="越权编辑", provider=provider
        ) is None
        assert await store.delete("u2", first["id"]) is False

        assert (await store.set_enabled("u1", False))["enabled"] is False
        assert await store.search(
            "u1", "采购申请", provider, top_k=3, min_similarity=0.0
        ) == []
        try:
            await store.create(
                "u1",
                kind="preference",
                content="补充偏好",
                provider=provider,
                automatic=True,
            )
            raise AssertionError("关闭开关后自动写入应被拒绝")
        except PermissionError:
            pass
        manual = await store.create(
            "u1", kind="topic", content="常问付款账期", provider=provider
        )
        assert manual["id"] != first["id"]

        assert await store.clear("u1", keyword="付款") == 1
        assert await store.clear("u1") == 1
        assert await store.list("u1") == []

    asyncio.run(exercise())


def test_memory_rejects_sensitive_and_overlong_content():
    """密钥、密码等敏感信息与超长正文不能进入向量库。"""

    async def exercise():
        """敏感词和超长内容分别抛出可读的 ValueError。"""
        store = MemoryStore(None, max_content_chars=20, max_items=5)
        provider = HashEmbedding(16)
        for content in ("我的密码是 abc123", "a" * 21):
            try:
                await store.create(
                    "u1", kind="preference", content=content, provider=provider
                )
            except ValueError:
                continue
            raise AssertionError(f"应拒绝写入：{content}")
        assert await store.list("u1") == []

    asyncio.run(exercise())


def test_build_messages_injects_memory_beside_knowledge():
    """记忆以背景段落注入，同时保留知识库片段与原有角色顺序。"""
    messages = build_messages(
        [ChatMessage(role="user", content="库存还剩多少")],
        [{"filename": "制度.md", "chunk_index": 0, "content": "安全库存规则"}],
        tool_enabled=True,
        memories=[
            {"kind": "preference", "kind_label": "偏好", "content": "优先查询抗磨液压油"}
        ],
    )
    assert messages[0]["role"] == "system"
    system_text = str(messages[0]["content"])
    assert "用户长期记忆" in system_text
    assert "优先查询抗磨液压油" in system_text
    assert "安全库存规则" in system_text
    assert messages[-1] == {"role": "user", "content": "库存还剩多少"}


def test_memory_tool_requires_login_and_respects_switch():
    """记忆工具匿名拒绝，开关关闭时明确失败，开启后才按用户写入。"""

    async def exercise():
        """同一处理器覆盖三种边界条件。"""
        store = MemoryStore(None)
        provider = HashEmbedding(16)
        anonymous = ToolContext(None, "", user_id="")  # type: ignore[arg-type]
        denied = await remember_user_memory(
            MemoryRememberRequest(kind="preference", content="记住我的偏好"), anonymous
        )
        assert denied["ok"] is False

        disabled = ToolContext(  # type: ignore[arg-type]
            None,
            "",
            user_id="u1",
            memories=store,
            memory_provider=provider,
            memory_enabled=False,
        )
        switched_off = await remember_user_memory(
            MemoryRememberRequest(kind="preference", content="记住我的偏好"), disabled
        )
        assert switched_off["ok"] is False
        assert switched_off["error"]["code"] == "memory_disabled"

        enabled = ToolContext(  # type: ignore[arg-type]
            None,
            "",
            user_id="u1",
            memories=store,
            memory_provider=provider,
            memory_enabled=True,
        )
        saved = await remember_user_memory(
            MemoryRememberRequest(kind="supplier_fact", content="华东供应商支持账期"), enabled
        )
        assert saved["ok"] is True
        assert saved["data"]["kind_label"] == "供应商事实"
        assert [item["content"] for item in await store.list("u1")] == [
            "华东供应商支持账期"
        ]

    asyncio.run(exercise())


def test_handoff_trigger_interrupts_and_resumes_from_checkpoint():
    """明确转人工挂起检查点，人工回复后恢复并把记录置为已处理。"""

    async def exercise():
        """先运行首轮，再恢复一次人工回复，最后验证检查点不可重复恢复。"""
        settings = make_settings()
        checkpointer = MemorySaver()
        store = HandoffStore(None)
        thread_id = "user:memory-user:handoff-1"
        runtime = build_graph_runtime(
            settings,
            None,
            None,
            ConfirmationStore(300),
            AUTH,
            USER,
            deadline=time.monotonic() + settings.agent_timeout_seconds,
            thread_id=thread_id,
            handoffs=store,
            memories=MemoryStore(None),
            memory_provider=HashEmbedding(16),
            memory_enabled=True,
        )
        graph = build_agent_graph(checkpointer, settings)
        config = graph_config(thread_id, runtime)
        initial: dict[str, Any] = {
            "run_id": str(uuid4()),
            "input_messages": [
                ChatMessage(role="user", content="这个单子处理不了，我要转人工").model_dump()
            ],
            "hits": [],
        }
        events = [item async for item in stream_graph(graph, initial, config)]
        handoff_events = [payload for name, payload in events if name == "handoff"]
        assert handoff_events, "首轮应发出 handoff 事件"
        payload = handoff_events[0]
        snapshot = await graph.aget_state(config)
        assert snapshot.next == ("await_handoff",)

        waiting = await store.get(payload["id"])
        assert waiting is not None
        assert waiting["status"] == "waiting_human"
        assert waiting["context"]["query"].startswith("这个单子处理不了")

        # 真实接口先原子领取再恢复；检查点线程与记录保持一致。
        claimed = await store.claim(
            payload["id"],
            assigned_id="agent-1",
            assigned_name="客服小王",
            reply="已电话联系仓库确认",
        )
        assert claimed is not None
        assert claimed["status"] == "resumed"

        values = await resume_graph(
            graph,
            config,
            {"reply": "已电话联系仓库确认", "assigned_name": "客服小王"},
            settings.agent_timeout_seconds,
        )
        assert values is not None
        assert values["handoff_status"] == "closed"
        assert "已电话联系仓库确认" in values["final_text"]

        closed = await store.get(payload["id"])
        assert closed is not None
        assert closed["status"] == "closed"
        assert closed["reply"] == "已电话联系仓库确认"
        assert closed["assigned_name"] == "客服小王"

        assert await resume_graph(
            graph, config, {"reply": "重复回复", "assigned_name": "客服"}, 5
        ) is None

    asyncio.run(exercise())


def test_negative_handoff_wording_keeps_normal_answer():
    """否定说法不会触发转人工，普通咨询仍走原有决策链。"""

    async def exercise():
        """运行一句否定转人工的普通提问，不应出现 handoff 事件。"""
        settings = make_settings()
        runtime = build_graph_runtime(
            settings,
            None,
            None,
            ConfirmationStore(300),
            AUTH,
            USER,
            deadline=time.monotonic() + settings.agent_timeout_seconds,
            thread_id="user:memory-user:normal-1",
            handoffs=HandoffStore(None),
        )
        graph = build_agent_graph(MemorySaver(), settings)
        config = graph_config("user:memory-user:normal-1", runtime)
        events = [
            item
            async for item in stream_graph(
                graph,
                {
                    "run_id": str(uuid4()),
                    "input_messages": [
                        ChatMessage(role="user", content="不用转人工，谢谢").model_dump()
                    ],
                    "hits": [],
                },
                config,
            )
        ]
        assert not [name for name, _ in events if name == "handoff"]

    asyncio.run(exercise())


def test_handoff_permissions_follow_role_and_department():
    """普通用户只能看自己，客服按部门，管理员可跨部门处理。"""
    admin = {"id": "a1", "role": "admin", "department": "采购部"}
    clerk = {"id": "u1", "role": "user", "department": "采购部"}
    approver = {"id": "m1", "role": "approver", "department": "财务部"}
    customer_service = {
        "id": "c1",
        "role": "customer_service",
        "department": "采购部",
        "permissions": ["approvals:view"],
    }
    item = {"user_id": "u1", "department": "采购部"}
    assert _is_handoff_manager(admin) is True
    assert _is_handoff_manager(approver) is True
    assert _is_handoff_manager(customer_service) is True
    assert _is_handoff_manager(clerk) is False
    assert _handoff_department_scope(admin) == ""
    assert _handoff_department_scope(approver) == "财务部"
    assert _can_access_handoff(admin, item) is True
    assert _can_access_handoff(clerk, item) is True
    assert _can_access_handoff(customer_service, item) is True
    assert _can_access_handoff(approver, item) is False
    assert _can_access_handoff({"id": "u2", "role": "user", "department": "采购部"}, item) is False
