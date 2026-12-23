"""工具平台治理、写操作确认回执与管理员工具 API。"""

import asyncio
import json
from typing import Any

import httpx
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

from app.agent.graph import build_agent_graph, graph_config, resume_graph, stream_graph
from app.agent.runtime import build_graph_runtime
from app.config import Settings
from app.main import app
from app.schemas.api import ChatMessage
from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore
from app.services.tool_receipts import ToolReceiptStore
from app.tools.circuit import CircuitBreaker
from app.tools.handlers import HANDLERS, ToolContext
from app.tools.models import InventoryQuery
from app.tools.permissions import ALL_PERMISSIONS, APPROVAL_READ
from app.tools.registry import ToolSpec, build_registry, openai_schema
from app.tools.runtime import ToolRuntime
from app.tools.settings import ToolSettingsStore, configure_tool_settings


class FakeBusiness:
    """按路径返回固定业务数据，并记录写操作路径。"""

    def __init__(self, responses: dict[str, Any]):
        """保存路径前缀映射。"""
        self.responses = responses
        self.posted: list[tuple[str, dict[str, Any]]] = []
        self.calls: list[str] = []

    async def get(self, path: str, authorization: str, params: dict | None = None):
        """记录读取路径并按前缀返回夹具。"""
        self.calls.append(path)
        for prefix, payload in self.responses.items():
            if path.startswith(prefix):
                return payload
        raise BusinessError("not_found", "没有数据", 404)

    async def post(self, path: str, authorization: str, payload: dict):
        """记录确认后的业务写入。"""
        self.posted.append((path, payload))
        return {
            "id": "request-1",
            "requestNo": "PR-20261204103000-123",
            "status": "approved",
        }


def frontend_context(business: FakeBusiness, permissions=ALL_PERMISSIONS) -> ToolContext:
    """构造已登录管理员的工具上下文。"""
    return ToolContext(
        business,  # type: ignore[arg-type]
        "Bearer " + "a" * 64,
        user_id="user-1",
        role="admin",
        user_name="管理员",
        permissions=permissions,
    )


def test_registry_exposes_governance_and_disabled_state():
    """注册表为读工具配置有限重试，为写工具配置零重试并支持停用。"""
    registry = build_registry(HANDLERS, 8, disabled=frozenset({"get_inventory"}))
    assert registry["get_inventory"].enabled is False
    assert registry["get_inventory"].idempotent is True
    assert registry["get_inventory"].max_retries == 1
    write = registry["create_purchase_request_draft"]
    assert write.idempotent is False
    assert write.max_retries == 0
    assert write.confirm_required is True
    assert registry["decide_purchase_request"].confirm_required is True
    assert registry["decide_purchase_request"].required_permissions == {APPROVAL_READ}
    schema = openai_schema(registry["decide_purchase_request"])
    assert "request_no" in schema["function"]["parameters"]["properties"]


def test_idempotent_tool_retries_and_write_tool_does_not():
    """只读工具可在超时后重试一次，写工具即使配置重试也不自动执行。"""

    async def exercise():
        """分别验证读工具两次调用与写工具一次调用。"""
        read_calls = {"count": 0}

        async def flaky(args, context):
            """第一次返回超时，第二次成功。"""
            read_calls["count"] += 1
            if read_calls["count"] == 1:
                return {"ok": False, "data": None, "error": {"code": "timeout", "message": "超时"}}
            return {"ok": True, "data": {"items": []}, "error": None}

        read_spec = ToolSpec(
            name="flaky_read",
            description="测试重试",
            params_model=InventoryQuery,
            handler=flaky,
            read_only=True,
            confirm_required=False,
            idempotent=True,
            max_retries=1,
            retry_backoff_seconds=0,
        )
        runtime = ToolRuntime(
            {"flaky_read": read_spec},
            ConfirmationStore(300),
            None,  # type: ignore[arg-type]
            receipts=ToolReceiptStore(),
        )
        read_result = await runtime.execute(
            "flaky_read", "{}", frontend_context(FakeBusiness({})), "trace-read"
        )
        assert read_result.result["ok"] is True
        assert read_calls["count"] == 2

        write_calls = {"count": 0}

        async def unstable_write(args, context):
            """写工具每次返回超时，绝不能自动重放。"""
            write_calls["count"] += 1
            return {"ok": False, "data": None, "error": {"code": "timeout", "message": "超时"}}

        write_spec = ToolSpec(
            name="unstable_write",
            description="测试写工具不重试",
            params_model=read_spec.params_model,
            handler=unstable_write,
            read_only=False,
            confirm_required=True,
            idempotent=False,
            max_retries=3,
        )
        runtime = ToolRuntime(
            {"unstable_write": write_spec},
            ConfirmationStore(300),
            None,  # type: ignore[arg-type]
            receipts=ToolReceiptStore(),
        )
        await runtime.execute(
            "unstable_write", "{}", frontend_context(FakeBusiness({})), "trace-write"
        )
        assert write_calls["count"] == 1

    asyncio.run(exercise())


def test_circuit_breaker_opens_and_recovers_automatically():
    """连续失败达到阈值后拒绝调用，窗口结束后自动允许一次试探。"""
    clock = {"now": 0.0}
    breaker = CircuitBreaker(clock=lambda: clock["now"])
    calls = {"count": 0}

    async def unstable(args, context):
        """前两次失败，熔断恢复后成功。"""
        calls["count"] += 1
        if calls["count"] <= 2:
            return {"ok": False, "data": None, "error": {"code": "timeout", "message": "超时"}}
        return {"ok": True, "data": {}, "error": None}

    spec = ToolSpec(
        name="circuit_tool",
        description="测试熔断",
        params_model=InventoryQuery,
        handler=unstable,
        read_only=True,
        confirm_required=False,
        idempotent=False,
        circuit_failure_threshold=2,
        circuit_reset_seconds=10,
    )
    runtime = ToolRuntime(
        {"circuit_tool": spec},
        ConfirmationStore(300),
        None,  # type: ignore[arg-type]
        receipts=ToolReceiptStore(),
        breaker=breaker,
    )
    context = frontend_context(FakeBusiness({}))

    async def exercise():
        """先连续失败触发熔断，再等待窗口恢复。"""
        first = await runtime.execute("circuit_tool", "{}", context, "trace-1")
        second = await runtime.execute("circuit_tool", "{}", context, "trace-2")
        blocked = await runtime.execute("circuit_tool", "{}", context, "trace-3")
        assert first.result["error"]["code"] == "timeout"
        assert second.result["error"]["code"] == "timeout"
        assert blocked.result["error"]["code"] == "circuit_open"
        assert calls["count"] == 2
        clock["now"] = 11.0
        recovered = await runtime.execute("circuit_tool", "{}", context, "trace-4")
        assert recovered.result["ok"] is True

    asyncio.run(exercise())


def test_receipt_store_records_three_states_and_manual_resolution():
    """回执覆盖成功、失败、未知三态，未知结果只能被人工处置一次。"""

    async def exercise():
        """验证回执幂等创建、未知处置与冲突保护。"""
        store = ToolReceiptStore()
        pending = await store.create_pending(
            idempotency_key="idem-1",
            run_id="trace-1",
            thread_id="thread-1",
            tool_name="decide_purchase_request",
            action="approve_purchase_request",
            source_scope="POST /purchase-requests/{id}/approve",
            params={"request_no": "PR-1"},
            preview={"action": "approve"},
        )
        duplicate = await store.create_pending(
            idempotency_key="idem-1",
            run_id="trace-1",
            thread_id="thread-1",
            tool_name="decide_purchase_request",
            action="approve_purchase_request",
            source_scope="POST /purchase-requests/{id}/approve",
            params={},
            preview={},
        )
        assert duplicate["id"] == pending["id"]
        await store.mark_decision(
            idempotency_key="idem-1",
            status="unknown",
            confirmed_by="user-1",
            confirmed_by_name="管理员",
            confirmed_role="admin",
        )
        outcome, resolved = await store.resolve_unknown(
            receipt_id=pending["id"],
            resolution="succeeded",
            note="已在业务列表核对",
            admin_id="admin-1",
            admin_name="复核员",
        )
        assert outcome == "ok"
        assert resolved and resolved["status"] == "succeeded"
        assert resolved["resolution_note"] == "已在业务列表核对"
        conflict, _ = await store.resolve_unknown(
            receipt_id=pending["id"],
            resolution="failed",
            note="重复处置",
            admin_id="admin-1",
            admin_name="复核员",
        )
        assert conflict == "conflict"
        page = await store.list(status="succeeded", user_id="user-1", page=1, page_size=10)
        assert page["total"] == 1
        assert page["items"][0]["confirmed_by_name"] == "管理员"

    asyncio.run(exercise())


def test_approval_write_executes_only_after_confirmation_and_records_receipt():
    """审批工具先产出草案，确认后才调用业务接口并留下成功回执。"""

    business = FakeBusiness(
        {
            "/purchase-requests/by-no/": {
                "id": "request-1",
                "requestNo": "PR-20261204103000-123",
                "title": "补库",
                "status": "submitted",
                "applicantId": "applicant-1",
                "applicant": {"displayName": "申请人"},
                "totalAmount": 80,
            }
        }
    )
    settings = Settings(llm_api_key=SecretStr(""), agent_timeout_seconds=5)
    confirmations = ConfirmationStore(300)
    receipts = ToolReceiptStore()

    async def exercise():
        """运行图、暂停、确认恢复并检查回执。"""
        runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            "Bearer " + "a" * 64,
            {"id": "user-1", "displayName": "管理员", "role": "admin"},
            business=business,
            thread_id="thread-approval",
            receipts=receipts,
        )
        graph = build_agent_graph(MemorySaver(), settings)
        initial = {
            "run_id": "run-approval",
            "input_messages": [
                ChatMessage(
                    role="user",
                    content="审批通过 PR-20261204103000-123",
                ).model_dump()
            ],
            "hits": [],
        }
        events = [
            item
            async for item in stream_graph(
                graph, initial, graph_config("thread-approval", runtime)
            )
        ]
        confirmation = next(
            payload["confirmation"]
            for name, payload in events
            if name == "tool_result" and payload.get("confirmation")
        )
        # 确认前不得触达业务审批接口。
        assert business.posted == []
        token_status, pending = await confirmations.consume(
            confirmation["token"], "Bearer " + "a" * 64
        )
        assert token_status == "ok" and pending
        resume_runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            "Bearer " + "a" * 64,
            {"id": "user-1", "displayName": "管理员", "role": "admin"},
            business=business,
            thread_id="thread-approval",
            pending_write=pending,
            receipts=receipts,
        )
        values = await resume_graph(
            graph,
            graph_config("thread-approval", resume_runtime),
            {"decision": "approved"},
            settings.agent_timeout_seconds,
        )
        assert values and values["confirmation_status"] == "confirmed"
        assert business.posted[0][0].endswith("/purchase-requests/request-1/approve")
        receipt = await receipts.find_by_idempotency_key(pending.idempotency_key)
        assert receipt and receipt["status"] == "succeeded"
        assert receipt["confirmed_by"] == "user-1"
        assert receipt["confirmed_by_name"] == "管理员"
        assert receipt["confirmed_role"] == "admin"
        assert receipt["result_ref"] == "PR-20261204103000-123"

    asyncio.run(exercise())


def test_unknown_write_result_keeps_unknown_receipt_for_manual_resolution():
    """业务响应超时时保留未知回执，等待管理员人工核对。"""

    class TimeoutBusiness(FakeBusiness):
        """业务读取正常，确认提交返回上游不可用。"""

        async def post(self, path: str, authorization: str, payload: dict):
            """模拟业务服务超时。"""
            raise BusinessError("business_unavailable", "业务服务暂时不可用", 503)

    business = TimeoutBusiness(
        {
            "/purchase-requests/by-no/": {
                "id": "request-1",
                "requestNo": "PR-20261204103000-123",
                "title": "补库",
                "status": "submitted",
                "applicantId": "applicant-1",
                "applicant": {"displayName": "申请人"},
                "totalAmount": 80,
            }
        }
    )
    settings = Settings(llm_api_key=SecretStr(""), agent_timeout_seconds=5)
    confirmations = ConfirmationStore(300)
    receipts = ToolReceiptStore()

    async def exercise():
        """确认后检查未知状态与回执。"""
        runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            "Bearer " + "a" * 64,
            {"id": "user-1", "displayName": "管理员", "role": "admin"},
            business=business,
            thread_id="thread-unknown",
            receipts=receipts,
        )
        graph = build_agent_graph(MemorySaver(), settings)
        initial = {
            "run_id": "run-unknown",
            "input_messages": [
                ChatMessage(role="user", content="驳回 PR-20261204103000-123").model_dump()
            ],
            "hits": [],
        }
        events = [
            item
            async for item in stream_graph(
                graph, initial, graph_config("thread-unknown", runtime)
            )
        ]
        confirmation = next(
            payload["confirmation"]
            for name, payload in events
            if name == "tool_result" and payload.get("confirmation")
        )
        token_status, pending = await confirmations.consume(
            confirmation["token"], "Bearer " + "a" * 64
        )
        assert token_status == "ok" and pending
        resume_runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            "Bearer " + "a" * 64,
            {"id": "user-1", "displayName": "管理员", "role": "admin"},
            business=business,
            thread_id="thread-unknown",
            pending_write=pending,
            receipts=receipts,
        )
        values = await resume_graph(
            graph,
            graph_config("thread-unknown", resume_runtime),
            {"decision": "approved"},
            settings.agent_timeout_seconds,
        )
        assert values and values["confirmation_status"] == "unknown"
        receipt = await receipts.find_by_idempotency_key(pending.idempotency_key)
        assert receipt and receipt["status"] == "unknown"
        assert receipt["error"]["code"] == "business_unavailable"
        outcome, resolved = await receipts.resolve_unknown(
            receipt_id=receipt["id"],
            resolution="failed",
            note="业务列表没有该申请",
            admin_id="admin-1",
            admin_name="复核员",
        )
        assert outcome == "ok"
        assert resolved and resolved["status"] == "failed"

    asyncio.run(exercise())


def test_rejected_business_write_marks_failed_receipt_with_error():
    """业务明确拒绝时回执落为 failed，并保留错误码供管理员排查。"""

    class RejectBusiness(FakeBusiness):
        """审批读取正常，确认提交返回业务冲突。"""

        async def post(self, path: str, authorization: str, payload: dict):
            """模拟申请状态已被其他审批人改变。"""
            raise BusinessError("business_rejected", "申请状态已变化，请刷新后重试", 409)

    business = RejectBusiness(
        {
            "/purchase-requests/by-no/": {
                "id": "request-1",
                "requestNo": "PR-20261204103000-123",
                "title": "补库",
                "status": "submitted",
                "applicantId": "applicant-1",
                "applicant": {"displayName": "申请人"},
                "totalAmount": 80,
            }
        }
    )
    settings = Settings(llm_api_key=SecretStr(""), agent_timeout_seconds=5)
    confirmations = ConfirmationStore(300)
    receipts = ToolReceiptStore()

    async def exercise():
        """生成审批草案并确认，检查失败回执。"""
        runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            "Bearer " + "a" * 64,
            {"id": "user-1", "displayName": "管理员", "role": "admin"},
            business=business,
            thread_id="thread-failed",
            receipts=receipts,
        )
        graph = build_agent_graph(MemorySaver(), settings)
        initial = {
            "run_id": "run-failed",
            "input_messages": [
                ChatMessage(role="user", content="审批通过 PR-20261204103000-123").model_dump()
            ],
            "hits": [],
        }
        events = [
            item
            async for item in stream_graph(
                graph, initial, graph_config("thread-failed", runtime)
            )
        ]
        confirmation = next(
            payload["confirmation"]
            for name, payload in events
            if name == "tool_result" and payload.get("confirmation")
        )
        token_status, pending = await confirmations.consume(
            confirmation["token"], "Bearer " + "a" * 64
        )
        assert token_status == "ok" and pending
        resume_runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            "Bearer " + "a" * 64,
            {"id": "user-1", "displayName": "管理员", "role": "admin"},
            business=business,
            thread_id="thread-failed",
            pending_write=pending,
            receipts=receipts,
        )
        values = await resume_graph(
            graph,
            graph_config("thread-failed", resume_runtime),
            {"decision": "approved"},
            settings.agent_timeout_seconds,
        )
        assert values and values["confirmation_status"] == "failed"
        receipt = await receipts.find_by_idempotency_key(pending.idempotency_key)
        assert receipt and receipt["status"] == "failed"
        assert receipt["error"]["code"] == "business_rejected"
        assert receipt["result"] is None

    asyncio.run(exercise())


def test_decide_tool_requires_permission_and_produces_confirmation():
    """缺少审批动作权限时拒绝，具备权限时只生成草案不写业务表。"""

    async def exercise():
        """分别验证越权与正常草案。"""
        business = FakeBusiness(
            {
                "/purchase-requests/by-no/": {
                    "id": "request-1",
                    "requestNo": "PR-20261204103000-123",
                    "title": "补库",
                    "status": "submitted",
                    "applicantId": "applicant-1",
                    "applicant": {"displayName": "申请人"},
                    "totalAmount": 80,
                }
            }
        )
        runtime = ToolRuntime(
            build_registry(HANDLERS, 8),
            ConfirmationStore(300),
            None,  # type: ignore[arg-type]
            receipts=ToolReceiptStore(),
        )
        denied = await runtime.execute(
            "decide_purchase_request",
            json.dumps(
                {
                    "request_no": "PR-20261204103000-123",
                    "action": "approve",
                    "comment": "同意",
                }
            ),
            frontend_context(business, permissions=frozenset({APPROVAL_READ})),
            "trace-denied",
        )
        assert denied.result["error"]["code"] == "forbidden_tool"

        allowed = await runtime.execute(
            "decide_purchase_request",
            json.dumps(
                {
                    "request_no": "PR-20261204103000-123",
                    "action": "approve",
                    "comment": "同意",
                }
            ),
            frontend_context(business),
            "trace-allowed",
        )
        assert allowed.status == "pending_confirmation"
        assert allowed.confirmation and allowed.confirmation["receipt_id"]
        assert business.posted == []

    asyncio.run(exercise())


def _admin_session(request):
    """管理员会话 mock，只用于工具与回执 API。"""
    if request.url.path.endswith("/auth/session"):
        return httpx.Response(
            200, json={"id": "admin-1", "displayName": "管理员", "role": "admin"}
        )
    return httpx.Response(404, json={"message": "not found"})


def test_tool_catalog_and_receipt_api_support_admin_actions():
    """管理员可查看工具目录、停用工具并处置未知回执。"""
    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr(""))
        original_http = app.state.http
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(_admin_session))
        app.state.receipt_store = ToolReceiptStore()
        configure_tool_settings(ToolSettingsStore())
        headers = {"Authorization": "Bearer " + "a" * 64}
        try:
            catalog = client.get("/api/ai/tools", headers=headers)
            assert catalog.status_code == 200
            items = catalog.json()["items"]
            assert any(item["name"] == "decide_purchase_request" for item in items)
            assert all("params_schema" in item for item in items)

            disabled = client.put(
                "/api/ai/tools/get_inventory",
                headers=headers,
                json={"enabled": False},
            )
            assert disabled.status_code == 200
            assert disabled.json()["item"]["enabled"] is False

            pending = asyncio.run(
                app.state.receipt_store.create_pending(
                    idempotency_key="api-idem",
                    run_id="trace-api",
                    thread_id="thread-api",
                    tool_name="decide_purchase_request",
                    action="reject_purchase_request",
                    source_scope="POST /purchase-requests/{id}/reject",
                    params={"request_no": "PR-1"},
                    preview={"action": "reject"},
                )
            )
            asyncio.run(
                app.state.receipt_store.mark_decision(
                    idempotency_key="api-idem",
                    status="unknown",
                    confirmed_by="admin-1",
                    confirmed_by_name="管理员",
                    confirmed_role="admin",
                )
            )
            resolved = client.post(
                f"/api/ai/tool-receipts/{pending['id']}/resolve",
                headers=headers,
                json={"resolution": "failed", "note": "业务列表没有单据"},
            )
            assert resolved.status_code == 200
            assert resolved.json()["item"]["status"] == "failed"
            assert resolved.json()["item"]["resolution_note"] == "业务列表没有单据"
        finally:
            asyncio.run(app.state.http.aclose())
            app.state.http = original_http
            configure_tool_settings(ToolSettingsStore())


def test_non_admin_is_rejected_from_tool_platform_api():
    """普通账号不能读取工具目录或回执。"""
    def user_session(request):
        """普通账号会话 mock。"""
        if request.url.path.endswith("/auth/session"):
            return httpx.Response(200, json={"id": "user-1", "displayName": "员工", "role": "user"})
        return httpx.Response(404, json={"message": "not found"})

    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr(""))
        original_http = app.state.http
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(user_session))
        try:
            response = client.get(
                "/api/ai/tools",
                headers={"Authorization": "Bearer " + "a" * 64},
            )
            assert response.status_code == 403
        finally:
            asyncio.run(app.state.http.aclose())
            app.state.http = original_http


def test_legacy_write_draft_endpoints_are_offline_by_default():
    """n8n 旧写草稿接口默认返回 410，避免与主 Agent 并存两套写路径。"""
    with TestClient(app) as client:
        app.state.settings = Settings(
            llm_api_key=SecretStr(""),
            n8n_bridge_token=SecretStr("bridge-token"),
            legacy_write_drafts_enabled=False,
        )
        response = client.get(
            "/api/ai/write-drafts/operations/current-active",
            params={"session_id": "session-1"},
            headers={
                "X-Bridge-Token": "bridge-token",
                "Authorization": "Bearer " + "a" * 64,
            },
        )
        assert response.status_code == 410
        assert "已下线" in response.json()["detail"]
