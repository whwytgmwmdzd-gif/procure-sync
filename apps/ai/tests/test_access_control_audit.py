"""部门行级隔离与全量工具审计的回归测试。"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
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
from app.services.tool_audit import ToolAuditStore, safe_record_audit
from app.services.tool_receipts import ToolReceiptStore
from app.tools.handlers import HANDLERS, ToolContext
from app.tools.permissions import APPLICANT_PERMISSIONS
from app.tools.registry import build_registry
from app.tools.runtime import ToolRuntime


class DepartmentBusiness:
    """按 Bearer 凭据模拟 NestJS 的部门可见范围。"""

    def __init__(self) -> None:
        """准备三类账号的固定库存数据与调用计数。"""
        self.calls: list[tuple[str, str]] = []

    async def get(
        self,
        path: str,
        authorization: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """本部门和跨部门账号返回固定结果，越权凭据返回 403。"""
        self.calls.append((path, authorization))
        if path == "/inventory/summary":
            if authorization == "Bearer forbidden-token":
                raise BusinessError("forbidden", "当前账号无权访问其他部门的库存数据", 403)
            items = [
                {
                    "materialId": "material-a",
                    "code": "A-01",
                    "name": "本部门物料",
                    "unit": "件",
                    "balance": 5,
                    "belowSafety": False,
                }
            ]
            if authorization == "Bearer admin-token":
                items.append(
                    {
                        "materialId": "material-b",
                        "code": "B-01",
                        "name": "其他部门物料",
                        "unit": "箱",
                        "balance": 9,
                        "belowSafety": False,
                    }
                )
            return {"items": items}
        if path == "/materials/m1":
            return {
                "id": "m1",
                "code": "M-01",
                "name": "液压油",
                "unit": "桶",
            }
        raise BusinessError("not_found", "未找到测试接口", 404)

    async def post(
        self,
        path: str,
        authorization: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """记录是否在未确认阶段误触发业务写入。"""
        self.calls.append((path, authorization))
        return {
            "id": "request-1",
            "requestNo": "PR-20261223120000-001",
            "status": "approved",
        }


def build_context(
    business: DepartmentBusiness,
    authorization: str,
    *,
    role: str,
    department: str,
    permissions: frozenset[str] = APPLICANT_PERMISSIONS,
) -> ToolContext:
    """构造带有明确部门、角色和权限的工具上下文。"""
    return ToolContext(
        business,  # type: ignore[arg-type]
        authorization,
        user_id="user-local",
        role=role,
        user_name="测试账号",
        department=department,
        permissions=permissions,
        thread_id="thread-audit",
    )


def test_tool_runtime_enforces_department_scope_and_audits_every_call():
    """本部门可读、管理员可跨部门、越权与未授权调用均返回结构化结果并留痕。"""

    async def exercise() -> None:
        """按同一执行器连续调用四类账号，检查数据结果与审计字段。"""
        business = DepartmentBusiness()
        audits = ToolAuditStore()
        runtime = ToolRuntime(
            build_registry(HANDLERS, 8),
            ConfirmationStore(300),
            None,  # type: ignore[arg-type]
            receipts=ToolReceiptStore(),
            audits=audits,
        )
        local = await runtime.execute(
            "get_inventory",
            "{}",
            build_context(business, "Bearer local-token", role="user", department="采购部"),
            "run-local",
        )
        admin = await runtime.execute(
            "get_inventory",
            "{}",
            build_context(
                business, "Bearer admin-token", role="admin", department="采购部"
            ),
            "run-admin",
        )
        forbidden = await runtime.execute(
            "get_inventory",
            "{}",
            build_context(
                business, "Bearer forbidden-token", role="user", department="财务部"
            ),
            "run-forbidden",
        )
        no_permission = await runtime.execute(
            "get_inventory",
            "{}",
            build_context(
                business,
                "Bearer local-token",
                role="user",
                department="采购部",
                permissions=frozenset(),
            ),
            "run-no-permission",
        )
        assert local.result["ok"] is True
        assert local.result["data"]["count"] == 1
        assert admin.result["data"]["count"] == 2
        assert forbidden.result["error"]["code"] == "forbidden"
        assert no_permission.result["error"]["code"] == "forbidden_tool"
        # 未授权账号在触达业务接口前就被执行层拒绝。
        assert sum(1 for path, _ in business.calls if path == "/inventory/summary") == 3

        page = await audits.list(page_size=20)
        assert page["total"] == 4
        by_run = {item["run_id"]: item for item in page["items"]}
        assert by_run["run-local"]["allowed"] is True
        assert by_run["run-local"]["department"] == "采购部"
        assert by_run["run-local"]["result_status"] == "ok"
        assert by_run["run-admin"]["department"] == "采购部"
        assert by_run["run-forbidden"]["allowed"] is False
        assert by_run["run-forbidden"]["deny_reason"] == "forbidden"
        assert by_run["run-no-permission"]["allowed"] is False
        assert by_run["run-no-permission"]["deny_reason"] == "forbidden_tool"
        assert all(item["read_write"] == "read" for item in page["items"])

    asyncio.run(exercise())


def test_write_draft_audit_records_pending_confirmation_without_business_write():
    """写工具只生成草案和待确认审计，未确认前不调用业务写接口。"""

    async def exercise() -> None:
        """执行采购申请草稿，检查审计的写类型与关联字段。"""
        business = DepartmentBusiness()
        audits = ToolAuditStore()
        runtime = ToolRuntime(
            build_registry(HANDLERS, 8),
            ConfirmationStore(300),
            None,  # type: ignore[arg-type]
            receipts=ToolReceiptStore(),
            audits=audits,
        )
        execution = await runtime.execute(
            "create_purchase_request_draft",
            json.dumps(
                {
                    "items": [{"material_id": "m1", "quantity": 2, "unit_price": 10}],
                    "remark": "补库",
                }
            ),
            build_context(business, "Bearer local-token", role="user", department="采购部"),
            "run-write-draft",
        )
        assert execution.status == "pending_confirmation"
        assert execution.confirmation and execution.confirmation["receipt_id"]
        assert not any(path == "/purchase-requests" for path, _ in business.calls)

        page = await audits.list(tool_name="create_purchase_request_draft")
        assert page["total"] == 1
        item = page["items"][0]
        assert item["read_write"] == "write"
        assert item["confirmation_required"] is True
        assert item["confirmation_status"] == "pending"
        assert item["result_status"] == "pending_confirmation"
        assert item["allowed"] is True
        assert item["receipt_id"] == execution.confirmation["receipt_id"]
        assert item["run_id"] == "run-write-draft"
        assert item["arguments"]["items"][0]["material_id"] == "m1"

    asyncio.run(exercise())


def test_audit_store_redacts_filters_and_never_breaks_tool_flow():
    """审计参数脱敏、全部筛选条件生效，且审计写入异常不影响工具主流程。"""

    async def exercise() -> None:
        """先验证筛选与脱敏，再用故障仓库确认失败隔离。"""
        store = ToolAuditStore()
        local = await store.record(
            user_id="u1",
            user_name="甲",
            role="user",
            department="采购部",
            tool_name="get_inventory",
            read_write="read",
            result_status="ok",
            allowed=True,
            arguments={
                "password": "super-secret",
                "nested": {"authorization": "Bearer hidden", "remark": "正常参数"},
            },
            result={"ok": True, "data": {"text": "x" * 1200}},
            run_id="run-1",
        )
        denied = await store.record(
            user_id="u2",
            user_name="乙",
            role="approver",
            department="财务部",
            tool_name="list_suppliers",
            read_write="read",
            result_status="forbidden",
            allowed=False,
            deny_reason="forbidden",
            run_id="run-2",
        )
        await store.record(
            user_id="u1",
            user_name="甲",
            role="user",
            department="采购部",
            tool_name="create_purchase_request_draft",
            read_write="write",
            result_status="pending_confirmation",
            confirmation_required=True,
            confirmation_status="pending",
            allowed=True,
            run_id="run-3",
        )
        serialized = json.dumps(local, ensure_ascii=False)
        assert "super-secret" not in serialized
        assert "Bearer hidden" not in serialized
        assert local["arguments"]["password"] == "[已脱敏]"
        assert local["arguments"]["nested"]["authorization"] == "[已脱敏]"
        assert len(json.dumps(local["result"], ensure_ascii=False)) <= 800
        assert local["result"]["data"]["text"].endswith("…")

        now = datetime.now(UTC)
        filtered = await store.list(
            user_id="u2",
            department="财务部",
            tool_name="list_suppliers",
            result_status="forbidden",
            allowed=False,
            read_write="read",
            start=now - timedelta(minutes=1),
            end=now + timedelta(minutes=1),
        )
        assert filtered["total"] == 1 and filtered["items"][0]["id"] == denied["id"]
        future = await store.list(start=now + timedelta(days=1))
        assert future["total"] == 0
        write_only = await store.list(read_write="write")
        assert write_only["total"] == 1
        options = await store.options()
        assert {"id": "u1", "name": "甲"} in options["users"]
        assert "财务部" in options["departments"]

        class BrokenAuditStore(ToolAuditStore):
            """模拟审计数据库不可用，验证异常不会冒泡。"""

            async def record(self, **fields: Any) -> dict[str, Any]:
                """固定抛出异常，安全包装器应吞掉并返回空值。"""
                raise RuntimeError("audit database unavailable")

        assert await safe_record_audit(BrokenAuditStore(), tool_name="broken") is None
        business = DepartmentBusiness()
        runtime = ToolRuntime(
            build_registry(HANDLERS, 8),
            ConfirmationStore(300),
            None,  # type: ignore[arg-type]
            receipts=ToolReceiptStore(),
            audits=BrokenAuditStore(),
        )
        execution = await runtime.execute(
            "get_inventory",
            "{}",
            build_context(business, "Bearer local-token", role="user", department="采购部"),
            "run-audit-broken",
        )
        assert execution.result["ok"] is True

    asyncio.run(exercise())


class ConfirmationBusiness(DepartmentBusiness):
    """审批确认阶段返回固定成功或部门越权错误。"""

    def __init__(self, failure: BusinessError | None = None) -> None:
        """记录业务写入是否因部门越权而失败。"""
        super().__init__()
        self.failure = failure
        self.posts: list[tuple[str, dict[str, Any]]] = []

    async def get(
        self,
        path: str,
        authorization: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """提供一条待审批申请供审批草案生成。"""
        if path.startswith("/purchase-requests/by-no/"):
            return {
                "id": "request-1",
                "requestNo": "PR-20261223120000-001",
                "title": "补库申请",
                "status": "submitted",
                "applicantId": "applicant-1",
                "applicant": {"displayName": "申请人"},
                "totalAmount": 80,
            }
        return await super().get(path, authorization, params)

    async def post(
        self,
        path: str,
        authorization: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """确认后返回审批结果，或抛出业务侧跨部门拒绝。"""
        self.posts.append((path, payload))
        if self.failure:
            raise self.failure
        return {
            "id": "request-1",
            "requestNo": "PR-20261223120000-001",
            "status": "approved",
        }


def test_confirmation_execution_audits_approved_and_department_denied_writes():
    """用户确认后执行写入，成功与业务侧部门拒绝都记录确认人和结果。"""

    async def run_case(
        run_id: str,
        failure: BusinessError | None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """跑完整的中断与恢复流程，返回图终态和审计列表。"""
        settings = Settings(llm_api_key=SecretStr(""), agent_timeout_seconds=5)
        confirmations = ConfirmationStore(300)
        receipts = ToolReceiptStore()
        audits = ToolAuditStore()
        business = ConfirmationBusiness(failure)
        authorization = "Bearer local-token"
        user = {
            "id": "user-1",
            "displayName": "采购负责人",
            "role": "admin",
            "department": "采购部",
        }
        runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            authorization,
            user,
            business=business,
            thread_id=f"thread-{run_id}",
            receipts=receipts,
            audits=audits,
        )
        graph = build_agent_graph(MemorySaver(), settings)
        initial = {
            "run_id": run_id,
            "input_messages": [
                ChatMessage(
                    role="user",
                    content="审批通过 PR-20261223120000-001",
                ).model_dump()
            ],
            "hits": [],
        }
        events = [
            item
            async for item in stream_graph(
                graph,
                initial,
                graph_config(f"thread-{run_id}", runtime),
            )
        ]
        confirmation = next(
            payload["confirmation"]
            for name, payload in events
            if name == "tool_result" and payload.get("confirmation")
        )
        token_status, pending = await confirmations.consume(
            confirmation["token"], authorization
        )
        assert token_status == "ok" and pending
        resume_runtime = build_graph_runtime(
            settings,
            None,
            None,
            confirmations,
            authorization,
            user,
            business=business,
            thread_id=f"thread-{run_id}",
            pending_write=pending,
            receipts=receipts,
            audits=audits,
        )
        values = await resume_graph(
            graph,
            graph_config(f"thread-{run_id}", resume_runtime),
            {"decision": "approved"},
            settings.agent_timeout_seconds,
        )
        page = await audits.list(tool_name="decide_purchase_request", page_size=20)
        return values, page["items"]

    async def exercise() -> None:
        """分别检查确认成功和跨部门业务拒绝的审计字段。"""
        ok_values, ok_items = await run_case("run-confirm-ok", None)
        assert ok_values and ok_values["confirmation_status"] == "confirmed"
        ok_confirm = next(item for item in ok_items if item["action"] == "confirm_write")
        assert ok_confirm["allowed"] is True
        assert ok_confirm["result_status"] == "succeeded"
        assert ok_confirm["confirmation_status"] == "confirmed"
        assert ok_confirm["confirmed_by"] == "user-1"
        assert ok_confirm["confirmed_department"] == "采购部"
        assert ok_confirm["confirmed_at"]
        assert ok_confirm["run_id"] == "run-confirm-ok"
        assert ok_confirm["receipt_id"]

        denied_values, denied_items = await run_case(
            "run-confirm-forbidden",
            BusinessError("forbidden", "当前账号无权审批其他部门的采购申请", 403),
        )
        assert denied_values and denied_values["confirmation_status"] == "failed"
        denied_confirm = next(
            item for item in denied_items if item["action"] == "confirm_write"
        )
        assert denied_confirm["allowed"] is False
        assert denied_confirm["result_status"] == "forbidden"
        assert denied_confirm["deny_reason"] == "forbidden"
        # 用户已明确确认，因此仍记录确认人；拒绝结论同时保留操作账号与原因。
        assert denied_confirm["confirmed_by"] == "user-1"
        assert denied_confirm["error_message"] == "当前账号无权审批其他部门的采购申请"

    asyncio.run(exercise())


def _session_transport() -> httpx.MockTransport:
    """按 Bearer 凭据返回管理员、普通用户和越权账号会话。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """只实现会话校验路径，便于隔离审计 API 测试。"""
        if request.url.path.endswith("/auth/session"):
            authorization = request.headers.get("authorization", "")
            sessions = {
                "Bearer admin-token": {
                    "id": "admin-1",
                    "displayName": "管理员",
                    "role": "admin",
                    "department": "采购部",
                },
                "Bearer local-token": {
                    "id": "user-1",
                    "displayName": "普通员工",
                    "role": "user",
                    "department": "采购部",
                },
                "Bearer other-token": {
                    "id": "user-2",
                    "displayName": "其他员工",
                    "role": "user",
                    "department": "财务部",
                },
            }
            session = sessions.get(authorization)
            if session:
                return httpx.Response(200, json=session)
            return httpx.Response(401, json={"message": "登录已失效"})
        return httpx.Response(404, json={"message": "not found"})

    return httpx.MockTransport(handler)


def test_unconfirmed_and_mismatched_confirmations_are_audited_without_execution():
    """未确认和跨账号确认不会执行写入，但分别留下拒绝审计。"""

    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr(""))
        original_http = app.state.http
        original_audit = app.state.audit_store
        original_confirmations = app.state.confirmations
        app.state.http = httpx.AsyncClient(transport=_session_transport())
        audit_store = ToolAuditStore()
        confirmations = ConfirmationStore(300)
        app.state.audit_store = audit_store
        app.state.confirmations = confirmations
        try:
            token, _ = asyncio.run(
                confirmations.create(
                    tool_name="create_purchase_request_draft",
                    trace_id="run-unconfirmed",
                    authorization="Bearer local-token",
                    payload={"title": "不应创建"},
                    preview={"title": "不应创建"},
                    thread_id="thread-unconfirmed",
                    idempotency_key="idem-unconfirmed",
                )
            )
            declined = client.post(
                "/api/ai/confirm",
                headers={"Authorization": "Bearer local-token"},
                json={"token": token, "confirmed": False},
            )
            assert declined.status_code == 200
            assert declined.json()["error"]["code"] == "confirmation_required"

            mismatch = client.post(
                "/api/ai/confirm",
                headers={"Authorization": "Bearer other-token"},
                json={"token": token, "confirmed": True},
            )
            assert mismatch.status_code == 200
            assert mismatch.json()["error"]["code"] == "confirmation_forbidden"

            status, _ = asyncio.run(confirmations.inspect(token, "Bearer local-token"))
            assert status == "ok"
            page = asyncio.run(audit_store.list(page_size=20))
            assert page["total"] == 2
            by_deny_reason = {item["deny_reason"]: item for item in page["items"]}
            unconfirmed = by_deny_reason["confirmation_required"]
            assert unconfirmed["user_id"] == "user-1"
            assert unconfirmed["department"] == "采购部"
            assert unconfirmed["confirmation_status"] == "declined"
            assert unconfirmed["confirmed_by"] == ""
            assert unconfirmed["confirmed_at"] == ""
            forbidden = by_deny_reason["confirmation_forbidden"]
            assert forbidden["user_id"] == "user-2"
            assert forbidden["department"] == "财务部"
            assert forbidden["confirmed_by"] == ""
            assert forbidden["allowed"] is False
        finally:
            asyncio.run(app.state.http.aclose())
            app.state.http = original_http
            app.state.audit_store = original_audit
            app.state.confirmations = original_confirmations


def test_audit_api_requires_admin_and_applies_all_filters():
    """管理员可按全部条件筛选与查看审计，普通账号和匿名账号无权读取。"""

    async def seed(store: ToolAuditStore) -> tuple[str, str]:
        """准备不同部门、工具、读写类型与结果的三条审计。"""
        first = await store.record(
            user_id="user-1",
            user_name="普通员工",
            role="user",
            department="采购部",
            tool_name="get_inventory",
            read_write="read",
            result_status="ok",
            allowed=True,
            run_id="run-list-a",
        )
        second = await store.record(
            user_id="user-2",
            user_name="财务员工",
            role="user",
            department="财务部",
            tool_name="list_suppliers",
            read_write="read",
            result_status="forbidden",
            allowed=False,
            deny_reason="forbidden",
            run_id="run-list-b",
        )
        await store.record(
            user_id="user-1",
            user_name="普通员工",
            role="user",
            department="采购部",
            tool_name="create_purchase_request_draft",
            read_write="write",
            result_status="pending_confirmation",
            confirmation_required=True,
            confirmation_status="pending",
            allowed=True,
            run_id="run-list-c",
        )
        return first["id"], second["id"]

    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr(""))
        original_http = app.state.http
        original_audit = app.state.audit_store
        app.state.http = httpx.AsyncClient(transport=_session_transport())
        store = ToolAuditStore()
        app.state.audit_store = store
        try:
            first_id, denied_id = asyncio.run(seed(store))
            admin_headers = {"Authorization": "Bearer admin-token"}
            filtered = client.get(
                "/api/ai/audit-logs",
                headers=admin_headers,
                params={
                    "department": "财务部",
                    "tool_name": "list_suppliers",
                    "result_status": "forbidden",
                    "allowed": "false",
                    "read_write": "read",
                    "user_id": "user-2",
                    "from": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
                    "to": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                },
            )
            assert filtered.status_code == 200
            assert filtered.json()["total"] == 1
            assert filtered.json()["items"][0]["id"] == denied_id

            write_only = client.get(
                "/api/ai/audit-logs",
                headers=admin_headers,
                params={"read_write": "write", "page_size": 10},
            )
            assert write_only.status_code == 200
            assert write_only.json()["total"] == 1

            detail = client.get(
                f"/api/ai/audit-logs/{first_id}",
                headers=admin_headers,
            )
            assert detail.status_code == 200
            assert detail.json()["item"]["run_id"] == "run-list-a"

            options = client.get("/api/ai/audit-logs/options", headers=admin_headers)
            assert options.status_code == 200
            assert {"id": "user-1", "name": "普通员工"} in options.json()["users"]
            assert "采购部" in options.json()["departments"]
            assert any(
                item["name"] == "get_inventory" for item in options.json()["tools"]
            )

            catalog = client.get("/api/ai/tools", headers=admin_headers)
            assert catalog.status_code == 200
            assert all(
                item["data_scope"] == "department"
                and item["governance"]["data_scope"] == "department"
                for item in catalog.json()["items"]
            )

            for headers in (
                {"Authorization": "Bearer local-token"},
                {},
            ):
                list_response = client.get("/api/ai/audit-logs", headers=headers)
                detail_response = client.get(
                    f"/api/ai/audit-logs/{first_id}", headers=headers
                )
                assert list_response.status_code in {401, 403}
                assert detail_response.status_code in {401, 403}
        finally:
            asyncio.run(app.state.http.aclose())
            app.state.http = original_http
            app.state.audit_store = original_audit


def test_department_migration_sql_is_idempotent_and_backfills_legacy_rows():
    """部门迁移使用可重复 DDL，并为各核心业务表提供明确的回填链路。"""
    migration = (
        Path(__file__).resolve().parents[2]
        / "api"
        / "prisma"
        / "migrations"
        / "20261223000000_department_row_scope"
        / "migration.sql"
    ).read_text(encoding="utf-8")
    for table in (
        "suppliers",
        "purchase_requests",
        "stock_movements",
        "rfqs",
        "quotations",
        "purchase_orders",
        "purchase_invoices",
        "payments",
    ):
        assert f'ALTER TABLE "{table}" ADD COLUMN IF NOT EXISTS "department" TEXT;' in migration
        assert f'CREATE INDEX IF NOT EXISTS "{table}_department_idx"' in migration
    assert 'ALTER TABLE "users" ALTER COLUMN "department" SET NOT NULL;' in migration
    assert 'ALTER TABLE "users" ALTER COLUMN "department" SET DEFAULT \'未分配部门\';' in migration
    assert 'SET "department" = \'采购部\'' in migration
    assert 'SET "department" = COALESCE(' in migration
    # 回填链路必须逐表可追溯：申请→用户、库存→操作人、下游单据沿引用继承。
    assert 'WHERE u."id" = pr."applicant_id"' in migration
    assert 'WHERE u."id" = sm."operator_id"' in migration
    assert 'WHERE pr."id" = r."request_id"' in migration
    assert 'WHERE pr."id" = o."request_id"' in migration
    assert 'WHERE r."id" = o."rfq_id"' in migration
    assert 'WHERE s."id" = o."supplier_id"' in migration
    assert 'WHERE o."id" = i."order_id"' in migration
    assert 'WHERE i."id" = p."invoice_id"' in migration
    # 仅回填空值，重复执行不会覆盖业务方已维护的部门归属。
    assert migration.count('WHERE NULLIF(BTRIM(') >= 8
    assert migration.count('SET NOT NULL;') >= 9
    assert 'ON CONFLICT ("role_id", "permission") DO NOTHING;' in migration
