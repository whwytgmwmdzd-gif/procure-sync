"""LangGraph 图流转：正常链路、工具失败、确认中断与检查点恢复。"""

import asyncio
import json
import time
from typing import Any
from uuid import uuid4

import httpx
from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

from app.agent.graph import build_agent_graph, graph_config, resume_graph, stream_graph
from app.agent.runtime import build_graph_runtime
from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore

AUTH = "Bearer " + "a" * 64
USER = {"id": "graph-user", "role": "admin"}


class GraphBusiness:
    """图测试用固定业务接口，记录真正写入的次数。"""

    def __init__(self, responses: dict[str, Any]):
        """按路径前缀返回夹具数据。"""
        self.responses = responses
        self.posted: list[dict[str, Any]] = []

    async def get(self, path: str, authorization: str, params: dict | None = None):
        """路径前缀命中即返回，未命中按业务 404 处理。"""
        for prefix, payload in self.responses.items():
            if path.startswith(prefix):
                return payload
        raise BusinessError("not_found", "未找到业务数据", 404)

    async def post(self, path: str, authorization: str, payload: dict):
        """记录确认后的创建请求。"""
        self.posted.append(payload)
        return {"id": "request-graph", "requestNo": "PR-20261209100000-001", "status": "draft"}


def inventory_business() -> GraphBusiness:
    """提供一条低于安全库存的物料，覆盖“查询→草案”链路。"""
    return GraphBusiness(
        {
            "/inventory/summary": {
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
            },
            "/materials/": {
                "id": "11111111-1111-1111-1111-111111111111",
                "code": "MAT-001",
                "name": "抗磨液压油",
                "unit": "桶",
            },
        }
    )


def make_settings(**overrides: Any) -> Settings:
    """构造不依赖真实模型和数据库的图配置。"""
    values: dict[str, Any] = {
        "llm_api_key": SecretStr(""),
        "agent_timeout_seconds": 5,
        "tool_timeout_seconds": 1,
    }
    values.update(overrides)
    return Settings(**values)


def make_runtime(
    settings: Settings,
    business: GraphBusiness,
    thread_id: str,
    confirmations: ConfirmationStore,
    pending_write: Any = None,
):
    """装配图运行时；业务客户端由测试夹具提供。"""
    return build_graph_runtime(
        settings,
        None,
        None,
        confirmations,
        AUTH,
        USER,
        business=business,
        deadline=time.monotonic() + settings.agent_timeout_seconds,
        thread_id=thread_id,
        pending_write=pending_write,
    )


async def run_graph(
    settings: Settings,
    business: GraphBusiness,
    query: str,
    thread_id: str,
    checkpointer: Any,
    confirmations: ConfirmationStore | None = None,
) -> tuple[list[tuple[str, dict[str, Any]]], dict[str, Any], Any]:
    """运行一轮图，返回事件、最终状态和运行时对象。"""
    confirmations = confirmations or ConfirmationStore(300)
    runtime = make_runtime(settings, business, thread_id, confirmations)
    graph = build_agent_graph(checkpointer, settings)
    config = graph_config(thread_id, runtime)
    initial = {
        "run_id": str(uuid4()),
        "input_messages": [ChatMessage(role="user", content=query).model_dump()],
        "hits": [],
    }
    events = []
    async for item in stream_graph(graph, initial, config):
        events.append(item)
    snapshot = await graph.aget_state(config)
    return events, dict(snapshot.values), runtime


def find_confirmation(events: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """从 tool_result 帧取出一次性确认凭证。"""
    for name, payload in events:
        if name == "tool_result" and payload.get("confirmation"):
            return payload["confirmation"]
    raise AssertionError("没有找到确认卡片")


def test_graph_streams_tool_then_final_answer():
    """真实模型路径按“模型→工具→模型”流转，文字增量不重复。"""
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        """第一次要求查询库存，第二次返回最终回答。"""
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(
                200,
                text=(
                    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
                    '"function":{"name":"get_inventory","arguments":"{}"}}]}}]}\n\n'
                    "data: [DONE]\n\n"
                ),
            )
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"库存查询完成"}}]}\n\ndata: [DONE]\n\n',
        )

    async def exercise():
        """通过原 stream_agent 门面运行完整图。"""
        business = GraphBusiness({"/inventory/summary": {"items": []}})
        settings = make_settings(llm_api_key=SecretStr("test-key"))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            events = []
            async for item in stream_agent(
                settings,
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(300),
                [ChatMessage(role="user", content="查库存")],
                [],
                AUTH,
                business=business,
                user=USER,
            ):
                events.append(item)
        return events

    events = asyncio.run(exercise())
    names = [name for name, _ in events]
    assert "tool_call" in names and "tool_result" in names
    assert any(
        name == "token" and payload.get("content") == "库存查询完成"
        for name, payload in events
    )
    assert sum(1 for name in names if name == "token") == 1


def test_graph_reports_tool_failure_and_finishes():
    """只读工具失败时仍回填结构化错误，并由演示规则给出最终文本。"""
    business = GraphBusiness({"/inventory/summary": {"items": []}})
    settings = make_settings()
    events, state, _ = asyncio.run(
        run_graph(
            settings,
            business,
            "钢材库存还剩多少",
            f"run:{uuid4()}",
            MemorySaver(),
        )
    )
    result = next(payload for name, payload in events if name == "tool_result")
    assert result["ok"] is False
    assert result["error"]["code"] == "material_not_found"
    assert any(
        name == "token" and "不存在" in payload.get("content", "")
        for name, payload in events
    )
    assert state["answer_streamed"] is True


def test_confirmation_interrupt_resumes_with_new_graph():
    """中断后换一个编译实例仍能从检查点恢复，并且只写入一次。"""
    settings = make_settings()
    business = inventory_business()
    confirmations = ConfirmationStore(300)
    saver = MemorySaver()
    thread_id = f"run:{uuid4()}"
    events, state, _ = asyncio.run(
        run_graph(
            settings,
            business,
            "抗磨液压油库存还剩多少，不够的话帮我建一条采购申请",
            thread_id,
            saver,
            confirmations,
        )
    )
    assert state.get("pending_confirmation")
    assert business.posted == []
    confirmation = find_confirmation(events)
    token_status, pending = asyncio.run(confirmations.consume(confirmation["token"], AUTH))
    assert token_status == "ok" and pending is not None

    runtime = make_runtime(settings, business, thread_id, confirmations, pending)
    graph = build_agent_graph(saver, settings)
    config = graph_config(thread_id, runtime)
    values = asyncio.run(resume_graph(graph, config, {"decision": "approved"}, 5))
    assert values is not None
    assert values["confirmation_status"] == "confirmed"
    assert business.posted and business.posted[0]["items"][0]["quantity"] == 6

    again = asyncio.run(confirmations.consume(confirmation["token"], AUTH))
    assert again[0] == "expired"


def test_confirmation_cancel_does_not_write():
    """取消恢复只结束图，不调用业务创建接口。"""
    settings = make_settings()
    business = inventory_business()
    confirmations = ConfirmationStore(300)
    saver = MemorySaver()
    thread_id = f"run:{uuid4()}"
    events, _, _ = asyncio.run(
        run_graph(
            settings,
            business,
            "抗磨液压油库存还剩多少，不够的话帮我建一条采购申请",
            thread_id,
            saver,
            confirmations,
        )
    )
    confirmation = find_confirmation(events)
    token_status, pending = asyncio.run(confirmations.consume(confirmation["token"], AUTH))
    assert token_status == "ok" and pending is not None
    runtime = make_runtime(settings, business, thread_id, confirmations, pending)
    graph = build_agent_graph(saver, settings)
    values = asyncio.run(
        resume_graph(graph, graph_config(thread_id, runtime), {"decision": "cancelled"}, 5)
    )
    assert values is not None
    assert values["confirmation_status"] == "cancelled"
    assert business.posted == []


def test_checkpoint_state_does_not_contain_authorization():
    """检查点状态只保留业务消息，不写入 Authorization 明文。"""
    settings = make_settings()
    business = inventory_business()
    thread_id = f"run:{uuid4()}"
    saver = MemorySaver()
    asyncio.run(
        run_graph(
            settings,
            business,
            "抗油库存",
            thread_id,
            saver,
        )
    )
    serialized = json.dumps(
        saver.storage if hasattr(saver, "storage") else {}, ensure_ascii=False, default=str
    )
    assert AUTH not in serialized


def test_completed_checkpoint_thread_accepts_next_turn():
    """图正常结束后复用同一 thread_id，新输入会从 prepare 重新开始。"""
    settings = make_settings()
    business = GraphBusiness({"/inventory/summary": {"items": []}})
    saver = MemorySaver()
    thread_id = f"run:{uuid4()}"
    first, _, _ = asyncio.run(
        run_graph(settings, business, "你好", thread_id, saver)
    )
    second, state, _ = asyncio.run(
        run_graph(settings, business, "查一下库存", thread_id, saver)
    )
    assert first and second
    assert state["query"] == "查一下库存"
    assert any(name == "tool_result" for name, _ in second)
