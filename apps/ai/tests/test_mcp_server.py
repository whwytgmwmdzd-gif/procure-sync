"""MCP Streamable HTTP 协议、鉴权、确认写入与审计回归。"""

import asyncio
import json
from contextlib import contextmanager
from typing import Any, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import app
from app.mcp.protocol import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    MCP_DISABLED,
    MCP_PROTOCOL_VERSION,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SESSION_REQUIRED,
    UNAUTHORIZED,
)
from app.mcp.sessions import McpSessionStore
from app.services.confirmations import ConfirmationStore
from app.services.tool_audit import ToolAuditStore, configure_audit_store, get_audit_store
from app.services.tool_receipts import ToolReceiptStore, configure_receipt_store, get_receipt_store
from app.tools.handlers import HANDLERS
from app.tools.registry import build_registry, openai_schema
from app.tools.settings import ToolSettingsStore, configure_tool_settings, get_tool_settings_store


class FakeBusinessTransport:
    """模拟 NestJS 会话、库存、供应商、物料和采购申请写入。"""

    def __init__(self) -> None:
        """初始化可变的权限覆盖与写入记录。"""
        self.posted: list[tuple[str, dict[str, Any]]] = []
        # 模拟管理员在草案签发后撤销普通用户的建单权限。
        self.user_permissions = [
            "inventory:view",
            "suppliers:view",
            "purchase-requests:view",
            "purchase-requests:create",
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        """按路径返回固定业务夹具，越权库存请求返回 403。"""
        authorization = request.headers.get("authorization", "")
        if request.url.path.endswith("/auth/session"):
            sessions = {
                "Bearer admin-token": {
                    "id": "admin-1",
                    "displayName": "管理员",
                    "role": "admin",
                    "department": "采购部",
                },
                "Bearer user-token": {
                    "id": "user-1",
                    "displayName": "采购员",
                    "role": "user",
                    "department": "采购部",
                    "permissions": self.user_permissions,
                },
                "Bearer other-token": {
                    "id": "user-2",
                    "displayName": "财务员",
                    "role": "user",
                    "department": "财务部",
                    "permissions": ["inventory:view"],
                },
                "Bearer readonly-token": {
                    "id": "user-3",
                    "displayName": "只读账号",
                    "role": "user",
                    "department": "采购部",
                    "permissions": ["suppliers:view"],
                },
            }
            session = sessions.get(authorization)
            if session:
                return httpx.Response(200, json=session)
            return httpx.Response(401, json={"message": "登录已失效"})
        if request.url.path.endswith("/inventory/summary"):
            if authorization == "Bearer other-token":
                return httpx.Response(403, json={"message": "当前账号无权访问其他部门的库存数据"})
            items = [
                {
                    "materialId": "mat-1",
                    "code": "MAT-001",
                    "name": "抗磨液压油",
                    "spec": "46#",
                    "unit": "桶",
                    "status": "enabled",
                    "balance": 3,
                    "pendingInbound": 0,
                    "projectedBalance": 3,
                    "safetyStock": 10,
                    "belowSafety": True,
                    "shortage": 7,
                    "projectedBelowSafety": True,
                    "suggestedPurchase": 7,
                }
            ]
            keyword = request.url.params.get("keyword", "")
            if keyword and keyword not in {"抗磨液压油", "MAT-001"}:
                return httpx.Response(200, json={"items": []})
            return httpx.Response(200, json={"items": items})
        if request.url.path.endswith("/suppliers"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "supplier-1",
                            "code": "SUP-001",
                            "name": "测试供应商",
                            "status": "enabled",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/materials/mat-1"):
            return httpx.Response(
                200,
                json={"id": "mat-1", "code": "MAT-001", "name": "抗磨液压油", "unit": "桶"},
            )
        if request.url.path.endswith("/purchase-requests") and request.method == "POST":
            payload = json.loads(request.content.decode("utf-8"))
            self.posted.append((request.url.path, payload))
            return httpx.Response(
                200,
                json={
                    "id": "request-1",
                    "requestNo": "PR-MCP-001",
                    "status": "submitted",
                },
            )
        if request.url.path.endswith("/purchase-requests/by-no/PR-MCP-001"):
            return httpx.Response(
                200,
                json={
                    "id": "request-1",
                    "requestNo": "PR-MCP-001",
                    "status": "submitted",
                    "applicantId": "user-1",
                },
            )
        return httpx.Response(404, json={"message": "未找到测试接口"})


class FailingAuditStore(ToolAuditStore):
    """模拟审计库不可用，验证失败写审计不影响工具返回。"""

    async def record(self, **fields: Any) -> dict[str, Any]:
        """任何审计写入都抛出异常，由 safe_record_audit 捕获。"""
        raise RuntimeError("审计库不可用")


@contextmanager
def mcp_environment(
    enabled: bool = True,
) -> Iterator[tuple[TestClient, FakeBusinessTransport, Any]]:
    """启动测试应用并注入内存业务、确认、回执、审计与会话存储。"""
    with TestClient(app) as client:
        original_settings = app.state.settings
        original_http = app.state.http
        original_pool = app.state.pool
        original_confirmations = app.state.confirmations
        original_receipts = app.state.receipt_store
        original_audits = app.state.audit_store
        original_sessions = getattr(app.state, "mcp_sessions", None)
        original_global_receipts = get_receipt_store()
        original_global_audits = get_audit_store()
        original_global_settings = get_tool_settings_store()
        transport = FakeBusinessTransport()
        audits = ToolAuditStore()
        app.state.settings = Settings(
            mcp_enabled=enabled,
            llm_api_key=SecretStr(""),
            api_base_url="http://test/api",
        )
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
        # 测试不读写真实数据库；退出前恢复原连接池，让 lifespan 正常关闭。
        app.state.pool = None
        app.state.confirmations = ConfirmationStore(300)
        app.state.receipt_store = ToolReceiptStore()
        app.state.audit_store = audits
        app.state.mcp_sessions = McpSessionStore(1800, 32)
        configure_receipt_store(app.state.receipt_store)
        configure_audit_store(audits)
        configure_tool_settings(ToolSettingsStore())
        try:
            yield client, transport, audits
        finally:
            asyncio.run(app.state.http.aclose())
            app.state.settings = original_settings
            app.state.http = original_http
            app.state.pool = original_pool
            app.state.confirmations = original_confirmations
            app.state.receipt_store = original_receipts
            app.state.audit_store = original_audits
            app.state.mcp_sessions = original_sessions
            configure_receipt_store(original_global_receipts)
            configure_audit_store(original_global_audits)
            configure_tool_settings(original_global_settings)


def initialize(
    client: TestClient,
    authorization: str = "Bearer admin-token",
    client_name: str = "test-client",
) -> tuple[httpx.Response, str]:
    """执行 initialize 并返回响应与会话头。"""
    response = client.post(
        "/api/ai/mcp",
        headers={"Authorization": authorization},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": "0.1"},
            },
        },
    )
    return response, response.headers.get("Mcp-Session-Id", "")


def rpc(
    client: TestClient,
    session_id: str,
    authorization: str,
    method: str,
    params: dict[str, Any] | None = None,
    request_id: int = 2,
) -> httpx.Response:
    """带会话与协议版本调用 MCP JSON-RPC 方法。"""
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        payload["id"] = request_id
    if params is not None:
        payload["params"] = params
    return client.post(
        "/api/ai/mcp",
        headers={
            "Authorization": authorization,
            "Mcp-Session-Id": session_id,
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        },
        json=payload,
    )


def test_initialize_requires_auth_and_handles_protocol_errors():
    """未认证、协议错误、未知方法、会话结束均返回规范 JSON-RPC 结果。"""
    with mcp_environment() as (client, _, _):
        unauthenticated = client.post(
            "/api/ai/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert unauthenticated.status_code == 401
        assert unauthenticated.json()["error"]["code"] == UNAUTHORIZED

        response, session_id = initialize(client)
        assert response.status_code == 200
        assert session_id
        body = response.json()
        assert body["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
        assert body["result"]["capabilities"]["tools"]["listChanged"] is False
        assert body["result"]["serverInfo"]["name"] == "procure-sync-ai"

        initialized = rpc(
            client,
            session_id,
            "Bearer admin-token",
            "notifications/initialized",
            request_id=None,
        )
        assert initialized.status_code == 202

        pong = rpc(client, session_id, "Bearer admin-token", "ping")
        assert pong.json()["result"] == {}

        unknown = rpc(client, session_id, "Bearer admin-token", "resources/list")
        assert unknown.json()["error"]["code"] == METHOD_NOT_FOUND

        invalid = rpc(client, session_id, "Bearer admin-token", "tools/call", {})
        assert invalid.json()["error"]["code"] == INVALID_PARAMS

        malformed = client.post(
            "/api/ai/mcp",
            headers={"Authorization": "Bearer admin-token"},
            content=b"{bad json",
        )
        assert malformed.status_code == 400
        assert malformed.json()["error"]["code"] == PARSE_ERROR

        missing_session = client.post(
            "/api/ai/mcp",
            headers={"Authorization": "Bearer admin-token"},
            json={"jsonrpc": "2.0", "id": 9, "method": "ping"},
        )
        assert missing_session.status_code == 404
        assert missing_session.json()["error"]["code"] == SESSION_REQUIRED

        assert client.get("/api/ai/mcp").status_code == 405
        deleted = client.delete(
            "/api/ai/mcp",
            headers={
                "Authorization": "Bearer admin-token",
                "Mcp-Session-Id": session_id,
            },
        )
        assert deleted.status_code == 204
        after_delete = rpc(client, session_id, "Bearer admin-token", "ping")
        assert after_delete.status_code == 404


def test_tools_list_uses_registry_schema_and_permission_filter():
    """工具清单来自注册表，写工具补充确认字段，普通账号只看到有权限工具。"""
    with mcp_environment() as (client, _, _):
        _, admin_session = initialize(client)
        listed = rpc(client, admin_session, "Bearer admin-token", "tools/list")
        tools = {item["name"]: item for item in listed.json()["result"]["tools"]}
        assert len(tools) == len(HANDLERS)
        registry = build_registry(HANDLERS, 8)
        for name, spec in registry.items():
            assert tools[name]["description"] == spec.description
            expected = openai_schema(spec)["function"]["parameters"]["properties"]
            assert set(expected) <= set(tools[name]["inputSchema"]["properties"])
        write_tool = tools["create_purchase_request_draft"]
        assert "confirmation_token" in write_tool["inputSchema"]["properties"]
        assert write_tool["annotations"]["readOnlyHint"] is False
        assert write_tool["_meta"]["procureSync/confirmationRequired"] is True

        _, user_session = initialize(client, "Bearer user-token", "user-client")
        user_list = rpc(client, user_session, "Bearer user-token", "tools/list")
        user_names = {item["name"] for item in user_list.json()["result"]["tools"]}
        assert {"get_inventory", "list_suppliers"} <= user_names
        assert "get_purchase_order_status" not in user_names
        assert "decide_purchase_request" not in user_names

        configure_tool_settings(ToolSettingsStore())
        asyncio.run(get_tool_settings_store().set_enabled("get_inventory", False, "admin-1"))
        disabled_list = rpc(client, admin_session, "Bearer admin-token", "tools/list")
        disabled_names = {item["name"] for item in disabled_list.json()["result"]["tools"]}
        assert "get_inventory" not in disabled_names


def test_tools_call_read_success_failure_and_permission_audit():
    """只读工具成功、工具失败、无权限与跨部门拒绝都返回 isError 并写 source=mcp 审计。"""
    with mcp_environment() as (client, _, audits):
        _, session = initialize(client)
        success = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {"name": "get_inventory", "arguments": {"material_name": "抗磨液压油"}},
        )
        result = success.json()["result"]
        assert result["isError"] is False
        assert result["structuredContent"]["data"]["items"][0]["material_id"] == "mat-1"
        assert "抗磨液压油" in result["content"][0]["text"]

        failed = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {"name": "get_inventory", "arguments": {"material_name": "不存在"}},
        )
        assert failed.json()["result"]["isError"] is True
        assert (
            failed.json()["result"]["structuredContent"]["error"]["code"]
            == "material_not_found"
        )

        invalid = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {"name": "get_inventory", "arguments": {"material_name": "x" * 101}},
        )
        assert invalid.json()["result"]["isError"] is True
        assert (
            invalid.json()["result"]["structuredContent"]["error"]["code"]
            == "invalid_arguments"
        )

        unknown = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {"name": "drop_table", "arguments": {}},
        )
        assert unknown.json()["error"]["code"] == INVALID_PARAMS

        _, readonly_session = initialize(client, "Bearer readonly-token", "readonly")
        forbidden = rpc(
            client,
            readonly_session,
            "Bearer readonly-token",
            "tools/call",
            {"name": "get_inventory", "arguments": {}},
        )
        assert forbidden.json()["result"]["isError"] is True
        assert (
            forbidden.json()["result"]["structuredContent"]["error"]["code"]
            == "forbidden_tool"
        )

        _, other_session = initialize(client, "Bearer other-token", "other")
        cross_department = rpc(
            client,
            other_session,
            "Bearer other-token",
            "tools/call",
            {"name": "get_inventory", "arguments": {}},
        )
        assert cross_department.json()["result"]["isError"] is True
        assert (
            cross_department.json()["result"]["structuredContent"]["error"]["code"]
            == "forbidden"
        )

        page = asyncio.run(audits.list(page_size=50))
        mcp_items = [item for item in page["items"] if item["source"] == "mcp"]
        assert mcp_items
        assert {item["client"] for item in mcp_items} <= {
            "test-client/0.1",
            "readonly/0.1",
            "other/0.1",
        }
        assert all(item["run_id"] for item in mcp_items)
        denied = next(item for item in mcp_items if item["deny_reason"] == "forbidden")
        assert denied["allowed"] is False
        assert denied["department"] == "财务部"


def test_write_tool_requires_confirmation_then_executes_once():
    """写工具首次调用只返回草案，携带 token 二次调用才执行，重放被拒。"""
    with mcp_environment() as (client, transport, audits):
        _, session = initialize(client)
        draft = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {
                    "items": [{"material_id": "mat-1", "quantity": 2, "unit_price": 10}],
                    "remark": "MCP 演示",
                },
            },
        )
        pending = draft.json()["result"]
        assert pending["isError"] is False
        assert pending["structuredContent"]["status"] == "pending_confirmation"
        token = pending["structuredContent"]["confirmation"]["token"]
        assert token
        assert transport.posted == []

        confirmed = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {"name": "create_purchase_request_draft", "arguments": {"confirmation_token": token}},
        )
        confirmed_result = confirmed.json()["result"]
        assert confirmed_result["isError"] is False
        assert confirmed_result["structuredContent"]["data"]["request"]["requestNo"] == "PR-MCP-001"
        assert len(transport.posted) == 1
        path, payload = transport.posted[0]
        assert path.endswith("/purchase-requests")
        assert payload["idempotencyKey"]

        replay = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {"name": "create_purchase_request_draft", "arguments": {"confirmation_token": token}},
        )
        assert replay.json()["result"]["isError"] is True
        assert (
            replay.json()["result"]["structuredContent"]["error"]["code"]
            == "confirmation_expired"
        )
        assert len(transport.posted) == 1

        page = asyncio.run(audits.list(source="mcp", page_size=50))
        pending_audit = next(
            item
            for item in page["items"]
            if item["tool_name"] == "create_purchase_request_draft"
            and item["result_status"] == "pending_confirmation"
        )
        assert pending_audit["confirmation_status"] == "pending"
        assert pending_audit["receipt_id"]
        confirmed_audit = next(
            item
            for item in page["items"]
            if item["action"] == "confirm_write" and item["result_status"] == "succeeded"
        )
        assert confirmed_audit["result_status"] == "succeeded"
        assert confirmed_audit["confirmed_by"] == "admin-1"
        assert confirmed_audit["confirmation_status"] == "confirmed"
        assert confirmed_audit["source"] == "mcp"


def test_write_confirmation_rejects_other_user_expired_and_revoked_permission():
    """他人 token、过期 token 与确认时权限被撤销都不会执行业务写入。"""
    with mcp_environment() as (client, transport, audits):
        _, admin_session = initialize(client)
        draft = rpc(
            client,
            admin_session,
            "Bearer admin-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"items": [{"material_id": "mat-1", "quantity": 1}]},
            },
        )
        admin_token = draft.json()["result"]["structuredContent"]["confirmation"]["token"]

        _, user_session = initialize(client, "Bearer user-token", "user-client")
        foreign = rpc(
            client,
            user_session,
            "Bearer user-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"confirmation_token": admin_token},
            },
        )
        assert foreign.json()["result"]["isError"] is True
        assert (
            foreign.json()["result"]["structuredContent"]["error"]["code"]
            == "confirmation_forbidden"
        )
        assert transport.posted == []

        # 他人失败不会烧毁 token，管理员仍可正常确认。
        confirmed = rpc(
            client,
            admin_session,
            "Bearer admin-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"confirmation_token": admin_token},
            },
        )
        assert confirmed.json()["result"]["isError"] is False
        assert len(transport.posted) == 1

        # 工具名不匹配时拒绝且不消费 token。
        mismatch_draft = rpc(
            client,
            admin_session,
            "Bearer admin-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"items": [{"material_id": "mat-1", "quantity": 1}]},
            },
        )
        mismatch_token = mismatch_draft.json()["result"]["structuredContent"]["confirmation"][
            "token"
        ]
        mismatch = rpc(
            client,
            admin_session,
            "Bearer admin-token",
            "tools/call",
            {
                "name": "decide_purchase_request",
                "arguments": {"confirmation_token": mismatch_token},
            },
        )
        assert mismatch.json()["result"]["isError"] is True
        assert (
            mismatch.json()["result"]["structuredContent"]["error"]["code"]
            == "confirmation_forbidden"
        )

        # 普通用户签发草案后管理员撤销建单权限，确认时必须失败。
        user_draft = rpc(
            client,
            user_session,
            "Bearer user-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"items": [{"material_id": "mat-1", "quantity": 1}]},
            },
        )
        user_token = user_draft.json()["result"]["structuredContent"]["confirmation"]["token"]
        transport.user_permissions = ["inventory:view"]
        revoked = rpc(
            client,
            user_session,
            "Bearer user-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"confirmation_token": user_token},
            },
        )
        assert revoked.json()["result"]["isError"] is True
        assert (
            revoked.json()["result"]["structuredContent"]["error"]["code"]
            == "forbidden_tool"
        )
        assert len(transport.posted) == 1

        # 使用 0 秒 TTL 的确认仓库模拟过期 token。
        app.state.confirmations = ConfirmationStore(0)
        expired_draft = rpc(
            client,
            admin_session,
            "Bearer admin-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"items": [{"material_id": "mat-1", "quantity": 1}]},
            },
        )
        expired_token = expired_draft.json()["result"]["structuredContent"]["confirmation"][
            "token"
        ]
        expired = rpc(
            client,
            admin_session,
            "Bearer admin-token",
            "tools/call",
            {
                "name": "create_purchase_request_draft",
                "arguments": {"confirmation_token": expired_token},
            },
        )
        assert expired.json()["result"]["isError"] is True
        assert (
            expired.json()["result"]["structuredContent"]["error"]["code"]
            == "confirmation_expired"
        )
        assert len(transport.posted) == 1


def test_audit_failure_does_not_break_mcp_tool_call():
    """审计仓库不可用时工具仍正常返回，失败只记服务端日志。"""
    with mcp_environment() as (client, _, _):
        app.state.audit_store = FailingAuditStore()
        configure_audit_store(app.state.audit_store)
        _, session = initialize(client)
        response = rpc(
            client,
            session,
            "Bearer admin-token",
            "tools/call",
            {"name": "list_suppliers", "arguments": {}},
        )
        assert response.status_code == 200
        assert response.json()["result"]["isError"] is False
        assert response.json()["result"]["structuredContent"]["data"]["count"] == 1


def test_mcp_disabled_and_invalid_request():
    """MCP 关闭时返回明确错误，非 JSON-RPC 对象按 invalid request 处理。"""
    with mcp_environment(enabled=False) as (client, _, _):
        disabled = client.post(
            "/api/ai/mcp",
            headers={"Authorization": "Bearer admin-token"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert disabled.status_code == 404
        assert disabled.json()["error"]["code"] == MCP_DISABLED

    with mcp_environment() as (client, _, _):
        batch = client.post(
            "/api/ai/mcp",
            headers={"Authorization": "Bearer admin-token"},
            json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
        )
        assert batch.status_code == 400
        assert batch.json()["error"]["code"] == INVALID_REQUEST

        invalid_version = client.post(
            "/api/ai/mcp",
            headers={"Authorization": "Bearer admin-token"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert invalid_version.status_code == 404


@pytest.mark.parametrize("token", ["", "Bearer invalid-token"])
def test_invalid_or_missing_login_is_rejected(token: str):
    """空令牌与无效令牌均返回 401，不创建 MCP 会话。"""
    with mcp_environment() as (client, _, _):
        headers = {"Authorization": token} if token else {}
        response = client.post(
            "/api/ai/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == UNAUTHORIZED
