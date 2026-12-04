"""覆盖工具 schema、运行时错误、确认 token、mock 链路与调用护栏。"""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import app
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore
from app.tools.handlers import HANDLERS, ToolContext
from app.tools.models import InventoryQuery
from app.tools.registry import ToolSpec, build_registry, openai_schema
from app.tools.runtime import ToolRuntime


class FakeBusiness:
    """按路径返回固定业务数据，避免单元测试依赖真实 NestJS。"""

    def __init__(self, responses: dict[str, object]):
        """保存路径到响应的映射，并记录写操作载荷。"""
        self.responses = responses
        self.posted: list[tuple[str, dict]] = []

    async def get(self, path: str, authorization: str, params: dict | None = None):
        """路径可以是前缀，查询参数不参与匹配。"""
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
    return runtime, ToolContext(business, "Bearer " + "a" * 64)  # type: ignore[arg-type]


def test_tool_schema_is_generated_and_marks_permissions():
    """四个工具都从 Pydantic 生成 schema，并带只读/确认标记。"""
    registry = build_registry(HANDLERS, 8)
    assert set(registry) == {
        "get_inventory",
        "list_suppliers",
        "get_purchase_request_status",
        "create_purchase_request_draft",
    }
    assert registry["get_inventory"].read_only is True
    assert registry["create_purchase_request_draft"].confirm_required is True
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
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        # 单元测试不写真实 trace 表，避免 Windows Proactor 事件循环连接池等待。
        app.state.pool = None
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


def test_mock_agent_honors_whole_turn_deadline():
    """无 Key 模式的工具执行同样受整轮截止时间限制。"""

    class SlowBusiness(FakeBusiness):
        """提供慢速库存响应，模拟检索之后超出剩余预算的工具。"""

        async def get(self, path: str, authorization: str, params: dict | None = None):
            """超过整轮时限后才返回库存，运行时必须取消调用。"""
            if path == "/inventory/summary":
                await asyncio.sleep(0.05)
            return await super().get(path, authorization, params)

    async def exercise():
        """以短期限消费 mock 流并收集工具状态。"""
        settings = Settings(
            llm_api_key=SecretStr(""),
            agent_timeout_seconds=0.01,
            tool_timeout_seconds=1,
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
            ):
                events.append(item)
        return events

    events = asyncio.run(exercise())
    assert any(
        name == "tool_result" and payload["status"] == "timeout"
        for name, payload in events
    )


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
        """模型流每次返回同一个工具调用，业务接口返回空库存。"""
        if request.url.path.endswith("/inventory/summary"):
            return httpx.Response(200, json=inventory)
        calls["count"] += 1
        body = (
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
            '"function":{"name":"get_inventory","arguments":"{}"}}]}}]}\n\n'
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
