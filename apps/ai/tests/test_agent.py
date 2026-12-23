"""覆盖工具 schema、运行时错误、确认 token、mock 链路与调用护栏。"""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

from app.config import Settings
from app.main import app
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore
from app.tools.handlers import HANDLERS, ToolContext
from app.tools.models import InventoryQuery
from app.tools.permissions import (
    ALL_PERMISSIONS,
    APPROVAL_READ,
    permissions_for_user,
)
from app.tools.registry import ToolSpec, build_registry, openai_schema
from app.tools.runtime import ToolRuntime


class FakeBusiness:
    """按路径返回固定业务数据，避免单元测试依赖真实 NestJS。"""

    def __init__(self, responses: dict[str, object]):
        """保存路径到响应的映射，并记录写操作载荷。"""
        self.responses = responses
        self.posted: list[tuple[str, dict]] = []
        # 记录读取调用，用于断言越权工具没有触达业务接口。
        self.calls: list[str] = []

    async def get(self, path: str, authorization: str, params: dict | None = None):
        """路径可以是前缀，查询参数不参与匹配。"""
        self.calls.append(path)
        for prefix, payload in self.responses.items():
            if path.startswith(prefix):
                return payload
        raise BusinessError("not_found", "物料不存在", 404)

    async def post(self, path: str, authorization: str, payload: dict):
        """记录确认后的真实写入请求。"""
        self.posted.append((path, payload))
        return {"id": "request-1", "requestNo": "PR-20261204103000-123", "status": "draft"}


def make_runtime(business: FakeBusiness, timeout: float = 8.0) -> tuple[ToolRuntime, ToolContext]:
    """构造带固定确认仓库的运行时，日志写入失败会被内部忽略。"""
    registry = build_registry(HANDLERS, timeout)
    runtime = ToolRuntime(registry, ConfirmationStore(300), pool=None)  # type: ignore[arg-type]
    context = ToolContext(
        business,  # type: ignore[arg-type]
        "Bearer " + "a" * 64,
        user_id="user-1",
        role="admin",
        permissions=ALL_PERMISSIONS,
    )
    return runtime, context


def test_tool_schema_is_generated_and_marks_permissions():
    """全部工具都从 Pydantic 生成 schema，并带只读、确认与权限标记。"""
    registry = build_registry(HANDLERS, 8)
    assert set(registry) == {
        "get_inventory",
        "list_suppliers",
        "get_purchase_request_status",
        "get_purchase_order_status",
        "get_quotation_comparison",
        "get_invoice_status",
        "get_payment_status",
        "get_inventory_movements",
        "list_pending_approvals",
        "create_purchase_request_draft",
        "decide_purchase_request",
        "remember_user_memory",
        "request_human_handoff",
    }
    assert registry["get_inventory"].read_only is True
    assert registry["create_purchase_request_draft"].confirm_required is True
    assert registry["list_pending_approvals"].required_permissions == {APPROVAL_READ}
    schema = openai_schema(registry["create_purchase_request_draft"])
    assert schema["function"]["name"] == "create_purchase_request_draft"
    parameters = schema["function"]["parameters"]
    assert "$defs" not in parameters
    assert parameters["properties"]["items"]["type"] == "array"
    assert "material_id" in parameters["properties"]["items"]["items"]["properties"]


def test_runtime_returns_readable_validation_and_timeout_errors():
    """参数缺失和超时都返回结构化中文错误，不向模型抛异常。"""

    async def slow_handler(args, context):
        """模拟慢业务接口。"""
        await asyncio.sleep(0.2)
        return {"ok": True, "data": {}, "error": None}

    async def exercise():
        """分别验证校验失败和超时。"""
        business = FakeBusiness({})
        runtime, context = make_runtime(business, timeout=0.01)
        invalid = await runtime.execute(
            "create_purchase_request_draft", "{}", context, "trace-invalid"
        )
        assert invalid.result["ok"] is False
        assert invalid.result["error"]["code"] == "invalid_arguments"
        assert "items 缺少必填参数" in invalid.result["error"]["message"]

        spec = ToolSpec(
            name="slow_tool",
            description="测试超时",
            params_model=InventoryQuery,
            handler=slow_handler,
            read_only=True,
            confirm_required=False,
            timeout=0.01,
        )
        slow = ToolRuntime({"slow_tool": spec}, ConfirmationStore(300), pool=None)  # type: ignore[arg-type]
        timed_out = await slow.execute("slow_tool", {}, context, "trace-timeout")
        assert timed_out.result["error"]["code"] == "timeout"
        assert "超时" in timed_out.result["error"]["message"]

    asyncio.run(exercise())


def test_business_http_error_is_converted_with_chinese_message():
    """NestJS 404 转成中文 not_found，不暴露响应正文。"""

    async def exercise():
        """调用查询申请状态工具，模拟业务 404。"""
        business = FakeBusiness({})
        runtime, context = make_runtime(business)
        execution = await runtime.execute(
            "get_purchase_request_status",
            json.dumps({"request_no": "PR-20261204103000-999"}),
            context,
            "trace-404",
        )
        assert execution.result["ok"] is False
        assert execution.result["error"]["code"] == "request_not_found"
        assert "未找到采购申请" in execution.result["error"]["message"]

    asyncio.run(exercise())


def test_confirmation_token_is_one_time_and_expires():
    """确认 token 只能消费一次，过期后不再返回载荷。"""

    async def exercise():
        """直接验证确认仓库。"""
        store = ConfirmationStore(ttl_seconds=1)
        token, _ = await store.create("tool", "trace", "Bearer x", {"items": []}, {})
        assert await store.pop(token) is not None
        assert await store.pop(token) is None
        short = ConfirmationStore(ttl_seconds=0)
        expired, _ = await short.create("tool", "trace", "Bearer x", {}, {})
        assert await short.pop(expired) is None
        reusable, _ = await store.create("tool", "trace", "Bearer owner", {}, {})
        state, item = await store.consume(reusable, "Bearer other")
        assert state == "forbidden" and item is None
        state, item = await store.consume(reusable, "Bearer owner")
        assert state == "ok" and item is not None

    asyncio.run(exercise())


def test_permission_matrix_is_fail_closed():
    """匿名没有业务权限，审批员独有队列权限，未登记角色按申请人处理。"""
    assert permissions_for_user(None) == frozenset()
    assert permissions_for_user({}) == frozenset()
    assert APPROVAL_READ not in permissions_for_user({"role": "buyer"})
    assert APPROVAL_READ in permissions_for_user({"role": "approver"})
    assert APPROVAL_READ in permissions_for_user({"role": "admin"})


def test_permission_matrix_prefers_session_permissions():
    """自定义角色按登录会话的真实按钮权限开放工具，而不是固定角色名。"""
    user = {
        "role": "custom-buyer",
        "permissions": [
            "inventory:view",
            "purchase-requests:view",
            "quotations:view",
            "orders:view",
        ],
    }
    granted = permissions_for_user(user)

    assert APPROVAL_READ not in granted
    assert "quotation:read" in granted
    assert "order:read" in granted
    assert "invoice:read" not in granted


def test_runtime_blocks_tool_outside_role_matrix():
    """执行层再次校验权限，模型虚构工具名也不会触达业务接口。"""

    async def exercise():
        """申请人尝试调用审批待办工具，应在业务请求前被拒绝。"""
        business = FakeBusiness({"/approvals/pending": {"items": [], "total": 0}})
        runtime, _ = make_runtime(business)
        applicant = ToolContext(
            business,  # type: ignore[arg-type]
            "Bearer applicant",
            role="buyer",
            permissions=permissions_for_user({"role": "buyer"}),
        )
        execution = await runtime.execute(
            "list_pending_approvals", {}, applicant, "trace-forbidden"
        )
        assert execution.status == "forbidden"
        assert execution.result["error"]["code"] == "forbidden_tool"
        assert business.calls == []

    asyncio.run(exercise())


def test_pending_approvals_tool_returns_normalized_summary():
    """审批待办工具只返回回答所需字段，并保留总数。"""

    async def exercise():
        """以管理员身份执行待办查询。"""
        business = FakeBusiness(
            {
                "/approvals/pending": {
                    "items": [
                        {
                            "requestNo": "PR-20261207100000-001",
                            "title": "车间耗材补货",
                            "applicant": {"displayName": "张三"},
                            "totalAmount": "128.50",
                            "items": [{"id": "item-1"}],
                            "submittedAt": "2026-12-07T02:00:00.000Z",
                        }
                    ],
                    "total": 7,
                }
            }
        )
        runtime, context = make_runtime(business)
        execution = await runtime.execute(
            "list_pending_approvals", {"limit": 5}, context, "trace-pending"
        )
        assert execution.result["ok"] is True
        data = execution.result["data"]
        assert data["count"] == 1
        assert data["total"] == 7
        assert data["items"][0]["total_amount"] == 128.5
        assert data["items"][0]["applicant"] == "张三"

    asyncio.run(exercise())


def test_react_agent_exposes_tools_by_role():
    """审批员能看到待办工具，普通申请人拿到的工具清单不含审批能力。"""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        """记录模型请求体并返回一句结束文本。"""
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n',
        )

    async def tool_names(role: str) -> set[str]:
        """按角色跑一轮对话，返回实际发给模型的工具名。"""
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            settings = Settings(llm_api_key=SecretStr("test-key"), agent_timeout_seconds=5)
            async for _ in stream_agent(
                settings,
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(300),
                [ChatMessage(role="user", content="有哪些待审批")],
                [],
                "Bearer " + role,
                user={"id": "user-1", "role": role},
            ):
                pass
        body = captured["body"]
        return {tool["function"]["name"] for tool in body.get("tools", [])}  # type: ignore[union-attr]

    assert "list_pending_approvals" in asyncio.run(tool_names("approver"))
    assert "list_pending_approvals" not in asyncio.run(tool_names("buyer"))


def test_mock_agent_creates_pending_draft_and_confirm_writes_once():
    """无 Key 时完成查询→草案→确认创建，第二次确认必须失效。"""
    inventory = {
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
    material = {
        "id": "11111111-1111-1111-1111-111111111111",
        "code": "MAT-001",
        "name": "抗磨液压油",
        "unit": "桶",
    }
    created = {"id": "request-1", "requestNo": "PR-20261204103000-123", "status": "draft"}
    posted: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """业务接口统一由 mock transport 返回。"""
        if request.url.path.endswith("/auth/session"):
            return httpx.Response(
                200, json={"id": "user-1", "displayName": "管理员", "role": "admin"}
            )
        if request.url.path.endswith("/inventory/summary"):
            return httpx.Response(200, json=inventory)
        if request.url.path.startswith("/api/materials/"):
            return httpx.Response(200, json=material)
        if request.url.path.endswith("/purchase-requests") and request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(201, json=created)
        return httpx.Response(404, json={"message": "not found"})

    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr(""))
        original = app.state.http
        original_pool = app.state.pool
        original_confirmations = app.state.confirmations
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        # 单元测试不写真实 trace 表，避免 Windows Proactor 事件循环连接池等待。
        app.state.pool = None
        # 确认凭证同样改用内存实现，保证单元测试不依赖 PostgreSQL。
        app.state.confirmations = ConfirmationStore(300)
        headers = {"Authorization": "Bearer " + "a" * 64}
        response = client.post(
            "/api/ai/chat",
            headers=headers,
            json={
                "messages": [
                    {
                        "role": "user",
                        "content": "抗磨液压油库存还剩多少，不够的话帮我建一条采购申请",
                    }
                ],
                "use_knowledge_base": False,
            },
        )

        assert response.status_code == 200
        assert "event: tool_call" in response.text
        assert "event: tool_result" in response.text
        assert "pending_confirmation" in response.text
        token = _find_confirmation_token(response.text)
        assert token

        confirmed = client.post(
            "/api/ai/confirm", headers=headers, json={"token": token, "confirmed": True}
        )
        assert confirmed.json()["ok"] is True
        assert posted and posted[0]["items"][0]["materialId"] == material["id"]
        assert posted[0]["items"][0]["quantity"] == 6

        again = client.post(
            "/api/ai/confirm", headers=headers, json={"token": token, "confirmed": True}
        )
        assert again.json()["ok"] is False
        assert again.json()["error"]["code"] == "confirmation_expired"
        asyncio.run(app.state.http.aclose())
        app.state.http = original
        app.state.pool = original_pool
        app.state.confirmations = original_confirmations


def test_mock_agent_honors_whole_turn_deadline():
    """无 Key 模式的工具执行同样受整轮截止时间限制。"""

    class SlowBusiness(FakeBusiness):
        """提供慢速库存响应，模拟检索之后超出剩余预算的工具。"""

        async def get(self, path: str, authorization: str, params: dict | None = None):
            """超过整轮时限后才返回库存，运行时必须取消调用。"""
            if path == "/inventory/summary":
                await asyncio.sleep(1.0)
            return await super().get(path, authorization, params)

    async def exercise():
        """以短期限消费 mock 流并收集工具状态。"""
        settings = Settings(
            llm_api_key=SecretStr(""),
                agent_timeout_seconds=0.5,
                tool_timeout_seconds=0.2,
        )
        business = SlowBusiness({"/inventory/summary": {"items": []}})
        events = []
        async with httpx.AsyncClient() as client:
            async for item in stream_agent(
                settings,
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(300),
                [ChatMessage(role="user", content="查库存")],
                [],
                "Bearer " + "a" * 64,
                business=business,
                user={"id": "user-1", "role": "admin"},
            ):
                events.append(item)
        return events

    events = asyncio.run(exercise())
    assert any(
        name == "tool_result" and payload["status"] == "timeout"
        for name, payload in events
    )


def test_mock_agent_cancel_endpoint_does_not_write():
    """取消接口消费 token 并结束图中断，不会触发业务创建。"""
    inventory = {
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
    material = {
        "id": "11111111-1111-1111-1111-111111111111",
        "code": "MAT-001",
        "name": "抗磨液压油",
        "unit": "桶",
    }
    posted: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """返回库存与物料夹具；若误触创建则记录下来。"""
        if request.url.path.endswith("/auth/session"):
            return httpx.Response(
                200, json={"id": "user-1", "displayName": "管理员", "role": "admin"}
            )
        if request.url.path.endswith("/inventory/summary"):
            return httpx.Response(200, json=inventory)
        if request.url.path.startswith("/api/materials/"):
            return httpx.Response(200, json=material)
        if request.url.path.endswith("/purchase-requests") and request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(201, json={"id": "request-1", "status": "draft"})
        return httpx.Response(404, json={"message": "not found"})

    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr(""))
        original_checkpointer = app.state.checkpointer
        original_http = app.state.http
        original_pool = app.state.pool
        original_confirmations = app.state.confirmations
        app.state.checkpointer = MemorySaver()
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        app.state.pool = None
        app.state.confirmations = ConfirmationStore(300)
        headers = {"Authorization": "Bearer " + "a" * 64}
        response = client.post(
            "/api/ai/chat",
            headers=headers,
            json={
                "messages": [
                    {"role": "user", "content": "抗磨液压油库存不够，帮我建一条采购申请"}
                ],
                "use_knowledge_base": False,
            },
        )
        token = _find_confirmation_token(response.text)
        assert token
        cancelled = client.post("/api/ai/cancel", headers=headers, json={"token": token})
        assert cancelled.json()["ok"] is True
        assert posted == []
        again = client.post(
            "/api/ai/confirm", headers=headers, json={"token": token, "confirmed": True}
        )
        assert again.json()["error"]["code"] == "confirmation_expired"
        asyncio.run(app.state.http.aclose())
        app.state.http = original_http
        app.state.pool = original_pool
        app.state.confirmations = original_confirmations
        app.state.checkpointer = original_checkpointer


def _find_confirmation_token(text: str) -> str | None:
    """从 SSE tool_result 帧中取出一次性 token。"""
    for frame in text.split("\n\n"):
        if not frame.startswith("event: tool_result"):
            continue
        data = next(
            (line[5:].strip() for line in frame.splitlines() if line.startswith("data:")),
            "",
        )
        payload = json.loads(data)
        confirmation = payload.get("confirmation")
        if confirmation:
            return confirmation["token"]
    return None


def test_react_loop_stops_at_five_tool_calls():
    """模型持续要求工具时，第六次之前返回上限提示而不是无限循环。"""
    inventory = {"items": []}
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        """模型流每次返回不同参数的同一工具，业务接口返回空库存。"""
        if request.url.path.endswith("/inventory/summary"):
            return httpx.Response(200, json=inventory)
        calls["count"] += 1
        # 参数逐次变化，确保命中的是工具次数上限而不是重复调用护栏。
        chunk = {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {
                                    "name": "get_inventory",
                                    "arguments": json.dumps(
                                        {"material_name": f"m{calls['count']}"},
                                        ensure_ascii=False,
                                    ),
                                },
                            }
                        ]
                    }
                }
            ]
        }
        body = (
            f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=body)

    async def exercise():
        """直接消费 agent 事件流，统计工具执行次数。"""
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            settings = Settings(
                llm_api_key=SecretStr("test-key"),
                agent_max_tool_calls=5,
                agent_timeout_seconds=10,
                tool_timeout_seconds=1,
            )
            events = []
            async for item in stream_agent(
                settings,
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(300),
                [ChatMessage(role="user", content="查库存")],
                [],
                "Bearer " + "a" * 64,
                user={"id": "user-1", "role": "admin"},
            ):
                events.append(item)
            return events

    events = asyncio.run(exercise())
    assert sum(1 for name, _ in events if name == "tool_result") == 5
    assert any(
        "调用上限" in payload.get("content", "")
        for name, payload in events
        if name == "token"
    )
    assert calls["count"] >= 6


def test_react_loop_stops_on_duplicate_tool_call():
    """同一工具同一参数重复出现时立即停止，并把原因写入 done 事件。"""
    inventory = {"items": []}

    def handler(request: httpx.Request) -> httpx.Response:
        """模型流每次返回完全相同的工具调用，用于触发重复调用护栏。"""
        if request.url.path.endswith("/inventory/summary"):
            return httpx.Response(200, json=inventory)
        body = (
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
            '"function":{"name":"get_inventory","arguments":"{}"}}]}}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=body)

    async def exercise():
        """消费事件流，返回工具结果数量与 done 事件。"""
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            settings = Settings(
                llm_api_key=SecretStr("test-key"),
                agent_timeout_seconds=10,
                tool_timeout_seconds=1,
            )
            events = []
            async for item in stream_agent(
                settings,
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(300),
                [ChatMessage(role="user", content="查库存")],
                [],
                "Bearer " + "a" * 64,
                user={"id": "user-1", "role": "admin"},
            ):
                events.append(item)
            return events

    events = asyncio.run(exercise())
    # 第一次执行成功后，第二次相同调用被拦截，不会重复触达业务接口。
    assert sum(1 for name, _ in events if name == "tool_result") == 1
    done = next(payload for name, payload in events if name == "done")
    assert done["stop_reason"] == "duplicate_tool_call"


def test_order_status_tool_projects_compact_fields():
    """订单工具只回传进度所需字段，避免整单快照塞满上下文。"""
    business = FakeBusiness(
        {
            "/orders": {
                "items": [
                    {
                        "orderNo": "PO-20261222090000-001",
                        "status": "received",
                        "supplier": {"name": "华北机电"},
                        "totalAmount": "1280.50",
                        "expectedDate": "2026-12-25T00:00:00.000Z",
                        "createdAt": "2026-12-20T02:00:00.000Z",
                    }
                ],
                "total": 3,
            }
        }
    )
    runtime, context = make_runtime(business)

    execution = asyncio.run(
        runtime.execute(
            "get_purchase_order_status", {"limit": 5}, context, "trace-order"
        )
    )

    assert execution.result["ok"] is True
    data = execution.result["data"]
    assert data["count"] == 1
    assert data["total"] == 3
    assert data["items"][0]["status_label"] == "已入库"
    assert data["items"][0]["supplier"] == "华北机电"
    assert execution.receipt["source_scope"] == "GET /orders"


def test_quotation_tool_compares_active_prices():
    """报价工具按关键字过滤，并从待比价报价中找出最低价。"""
    business = FakeBusiness(
        {
            "/quotations": {
                "items": [
                    {
                        "quotationNo": "QT-001",
                        "rfq": {"rfqNo": "RFQ-001", "title": "液压油询价"},
                        "supplier": {"name": "华北机电", "code": "SUP-001"},
                        "totalAmount": "1200.00",
                        "status": "submitted",
                        "validUntil": "2026-12-31T00:00:00.000Z",
                        "purchaseOrder": None,
                    },
                    {
                        "quotationNo": "QT-002",
                        "rfq": {"rfqNo": "RFQ-001", "title": "液压油询价"},
                        "supplier": {"name": "中原物资", "code": "SUP-002"},
                        "totalAmount": "980.00",
                        "status": "submitted",
                        "validUntil": "2026-12-31T00:00:00.000Z",
                        "purchaseOrder": None,
                    },
                ],
                "total": 2,
            }
        }
    )
    runtime, context = make_runtime(business)

    execution = asyncio.run(
        runtime.execute(
            "get_quotation_comparison",
            {"keyword": "RFQ-001", "limit": 5},
            context,
            "trace-quotation",
        )
    )

    data = execution.result["data"]
    assert data["count"] == 2
    assert data["lowest"]["quotation_no"] == "QT-002"
    assert data["lowest"]["total_amount"] == 980.0
    assert execution.receipt["source_scope"] == "GET /quotations"


def test_finance_tools_project_invoice_payment_and_movement_fields():
    """发票、付款、库存流水工具只返回回答所需字段，并保留来源接口。"""
    business = FakeBusiness(
        {
            "/invoices": {
                "items": [
                    {
                        "invoiceNo": "INV-001",
                        "order": {
                            "orderNo": "PO-001",
                            "supplier": {"name": "华北机电"},
                        },
                        "amount": "500.00",
                        "taxAmount": "65.00",
                        "remainingAmount": "200.00",
                        "status": "partially_paid",
                        "issuedAt": "2026-12-20T02:00:00.000Z",
                    }
                ],
                "total": 1,
            },
            "/payments": {
                "items": [
                    {
                        "paymentNo": "PAY-001",
                        "invoice": {
                            "invoiceNo": "INV-001",
                            "order": {
                                "orderNo": "PO-001",
                                "supplier": {"name": "华北机电"},
                            },
                        },
                        "amount": "300.00",
                        "method": "bank",
                        "status": "paid",
                        "paidAt": "2026-12-21T02:00:00.000Z",
                    }
                ],
                "total": 1,
            },
            "/inventory/movements": {
                "items": [
                    {
                        "id": "movement-1",
                        "material": {
                            "name": "抗磨液压油",
                            "code": "MAT-001",
                            "unit": "桶",
                        },
                        "type": "IN",
                        "quantity": "12.0000",
                        "referenceNo": "PO-001",
                        "remark": "采购入库",
                        "createdAt": "2026-12-21T03:00:00.000Z",
                    }
                ],
                "total": 1,
            },
        }
    )
    runtime, context = make_runtime(business)

    invoice = asyncio.run(
        runtime.execute("get_invoice_status", {"keyword": "PO-001"}, context, "trace-invoice")
    )
    payment = asyncio.run(
        runtime.execute("get_payment_status", {"method": "bank"}, context, "trace-payment")
    )
    movement = asyncio.run(
        runtime.execute(
            "get_inventory_movements",
            {"material_name": "液压油", "type": "IN"},
            context,
            "trace-movement",
        )
    )

    assert invoice.result["data"]["items"][0]["remaining_amount"] == 200.0
    assert invoice.result["data"]["items"][0]["status_label"] == "部分付款"
    assert payment.result["data"]["items"][0]["method_label"] == "银行转账"
    assert payment.result["data"]["items"][0]["order_no"] == "PO-001"
    assert movement.result["data"]["items"][0]["type_label"] == "入库"
    assert movement.result["data"]["items"][0]["material_code"] == "MAT-001"
    assert movement.receipt["source_scope"] == "GET /inventory/movements"
