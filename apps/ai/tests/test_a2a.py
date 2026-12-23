"""A2A 0.3.0 Agent Card、JSON-RPC 生命周期、SSE 与权限回归。"""

import asyncio
import importlib.util
import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

from app.a2a.bus import A2AEventBus
from app.a2a.executor import A2ATaskRunner
from app.a2a.protocol import (
    A2A_PROTOCOL_VERSION,
    CONTENT_TYPE_NOT_SUPPORTED,
    FORBIDDEN,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    PUSH_NOTIFICATION_NOT_SUPPORTED,
    TASK_NOT_CANCELABLE,
    TASK_NOT_FOUND,
    UNAUTHENTICATED,
    UNSUPPORTED_OPERATION,
)
from app.a2a.store import A2ATaskStore
from app.config import Settings
from app.main import app
from app.services.confirmations import ConfirmationStore
from app.services.tool_audit import ToolAuditStore, configure_audit_store, get_audit_store
from app.services.tool_receipts import (
    ToolReceiptStore,
    configure_receipt_store,
    get_receipt_store,
)
from app.tools.settings import ToolSettingsStore, configure_tool_settings, get_tool_settings_store


class FakeBusinessTransport:
    """模拟 NestJS 会话与库存接口，验证 A2A 复用真实工具权限链路。"""

    def __init__(self) -> None:
        """初始化固定会话；跨部门库存请求返回 403。"""
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        """按路径返回管理员、采购员与财务员会话和库存夹具。"""
        self.calls.append(request.url.path)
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
                    "permissions": ["inventory:view", "purchase-requests:view"],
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
                    "permissions": [],
                },
            }
            session = sessions.get(authorization)
            if session:
                return httpx.Response(200, json=session)
            return httpx.Response(401, json={"message": "登录已失效"})
        if request.url.path.endswith("/inventory/summary"):
            if authorization == "Bearer other-token":
                return httpx.Response(
                    403, json={"message": "当前账号无权访问其他部门的库存数据"}
                )
            keyword = request.url.params.get("keyword", "")
            if keyword and keyword not in {"抗磨液压油", "MAT-001"}:
                return httpx.Response(200, json={"items": []})
            return httpx.Response(
                200,
                json={
                    "items": [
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
                },
            )
        if request.url.path.endswith("/materials/mat-1"):
            return httpx.Response(
                200,
                json={"id": "mat-1", "code": "MAT-001", "name": "抗磨液压油", "unit": "桶"},
            )
        return httpx.Response(404, json={"message": "未找到测试接口"})


@contextmanager
def a2a_environment() -> Iterator[
    tuple[TestClient, FakeBusinessTransport, ToolAuditStore, A2ATaskRunner]
]:
    """启动测试应用，注入内存任务存储、事件总线与确定性 mock Agent。"""
    with TestClient(app) as client:
        original_settings = app.state.settings
        original_http = app.state.http
        original_pool = app.state.pool
        original_confirmations = app.state.confirmations
        original_checkpointer = app.state.checkpointer
        original_store = getattr(app.state, "a2a_store", None)
        original_bus = getattr(app.state, "a2a_bus", None)
        original_runner = getattr(app.state, "a2a_runner", None)
        original_audits = get_audit_store()
        original_receipts = get_receipt_store()
        original_tool_settings = get_tool_settings_store()
        transport = FakeBusinessTransport()
        audits = ToolAuditStore()
        receipts = ToolReceiptStore()
        settings = Settings(
            a2a_enabled=True,
            a2a_use_knowledge_base=False,
            llm_api_key=SecretStr(""),
            api_base_url="http://test/api",
            version="0.1.0",
        )
        http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
        store = A2ATaskStore(None)
        bus = A2AEventBus()
        runner = A2ATaskRunner(
            settings,
            http,
            None,
            ConfirmationStore(300),
            MemorySaver(),
            store,
            bus,
            audits=audits,
            receipts=receipts,
        )
        app.state.settings = settings
        app.state.http = http
        app.state.pool = None
        app.state.confirmations = ConfirmationStore(300)
        app.state.checkpointer = MemorySaver()
        app.state.a2a_store = store
        app.state.a2a_bus = bus
        app.state.a2a_runner = runner
        app.state.receipt_store = receipts
        app.state.audit_store = audits
        configure_receipt_store(app.state.receipt_store)
        configure_audit_store(audits)
        configure_tool_settings(ToolSettingsStore())
        try:
            yield client, transport, audits, runner
        finally:
            asyncio.run(http.aclose())
            app.state.settings = original_settings
            app.state.http = original_http
            app.state.pool = original_pool
            app.state.confirmations = original_confirmations
            app.state.checkpointer = original_checkpointer
            app.state.a2a_store = original_store
            app.state.a2a_bus = original_bus
            app.state.a2a_runner = original_runner
            configure_receipt_store(original_receipts)
            configure_audit_store(original_audits)
            configure_tool_settings(original_tool_settings)


def rpc(
    client: TestClient,
    method: str,
    params: dict[str, Any],
    *,
    authorization: str = "Bearer admin-token",
    request_id: int = 1,
) -> httpx.Response:
    """发送带登录凭据的 A2A JSON-RPC 请求。"""
    headers = {"Authorization": authorization} if authorization else {}
    return client.post(
        "/api/ai/a2a",
        headers=headers,
        json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
    )


def message_payload(
    text: str,
    *,
    task_id: str | None = None,
    context_id: str | None = None,
    skill_id: str = "inventory-status",
    blocking: bool | None = None,
) -> dict[str, Any]:
    """构造 A2A 用户消息与调用元数据。"""
    message: dict[str, Any] = {
        "kind": "message",
        "role": "user",
        "parts": [{"kind": "text", "text": text}],
        "messageId": str(uuid4()),
    }
    if task_id:
        message["taskId"] = task_id
    if context_id:
        message["contextId"] = context_id
    params: dict[str, Any] = {
        "message": message,
        "metadata": {
            "skillId": skill_id,
            "clientName": "采购审批助手 Agent",
        },
    }
    if blocking is not None:
        params["configuration"] = {"blocking": blocking}
    return params


def wait_task(
    client: TestClient,
    task_id: str,
    *,
    authorization: str = "Bearer admin-token",
    timeout: float = 5.0,
) -> dict[str, Any]:
    """轮询 tasks/get 直到终态，超时返回最后快照供断言失败信息使用。"""
    deadline = time.time() + timeout
    latest: dict[str, Any] = {}
    while time.time() < deadline:
        response = rpc(client, "tasks/get", {"id": task_id}, authorization=authorization)
        assert response.status_code == 200, response.text
        latest = response.json()["result"]
        if latest["status"]["state"] in {"completed", "failed", "canceled", "rejected"}:
            return latest
        time.sleep(0.03)
    return latest


def test_agent_card_is_public_and_url_is_request_or_config_driven():
    """Agent Card 匿名可读，包含规范字段；兼容旧路径与显式外部地址。"""
    with a2a_environment() as (client, _, _, _):
        response = client.get("/.well-known/agent-card.json")
        assert response.status_code == 200
        card = response.json()
        assert card["protocolVersion"] == A2A_PROTOCOL_VERSION
        assert card["name"]
        assert card["description"]
        assert card["url"].endswith("/api/ai/a2a")
        assert card["preferredTransport"] == "JSONRPC"
        assert card["capabilities"]["streaming"] is True
        assert card["capabilities"]["pushNotifications"] is False
        assert card["securitySchemes"]["bearerAuth"]["type"] == "http"
        assert card["security"] == [{"bearerAuth": []}]
        assert card["defaultInputModes"]
        assert card["defaultOutputModes"]
        skill_ids = {skill["id"] for skill in card["skills"]}
        assert {"procurement-policy-qa", "purchase-request-status"} <= skill_ids
        assert response.headers.get("etag")

        cached = client.get(
            "/.well-known/agent-card.json",
            headers={"If-None-Match": response.headers["etag"]},
        )
        assert cached.status_code == 304

        legacy = client.get("/.well-known/agent.json")
        assert legacy.status_code == 200
        assert legacy.headers.get("X-A2A-Legacy-Path") == "agent-card.json"
        assert legacy.json()["url"] == card["url"]

        app.state.settings = app.state.settings.model_copy(
            update={"a2a_public_base_url": "https://ai.example.com/"}
        )
        configured = client.get("/.well-known/agent-card.json").json()
        assert configured["url"] == "https://ai.example.com/api/ai/a2a"


def test_jsonrpc_errors_authentication_and_cross_user_rejection():
    """未认证、协议错误、未知任务与他人的任务都返回规范 JSON-RPC 错误。"""
    with a2a_environment() as (client, _, _, _):
        unauthenticated = client.post(
            "/api/ai/a2a",
            json={"jsonrpc": "2.0", "id": 1, "method": "tasks/get", "params": {}},
        )
        assert unauthenticated.status_code == 401
        assert unauthenticated.json()["error"]["code"] == UNAUTHENTICATED

        malformed = client.post(
            "/api/ai/a2a",
            headers={"Authorization": "Bearer admin-token"},
            content=b"{bad json",
        )
        assert malformed.status_code == 400
        assert malformed.json()["error"]["code"] == PARSE_ERROR

        batch = client.post(
            "/api/ai/a2a",
            headers={"Authorization": "Bearer admin-token"},
            json=[{"jsonrpc": "2.0", "id": 1, "method": "tasks/get", "params": {}}],
        )
        assert batch.status_code == 400
        assert batch.json()["error"]["code"] == INVALID_REQUEST

        missing_id = client.post(
            "/api/ai/a2a",
            headers={"Authorization": "Bearer admin-token"},
            json={"jsonrpc": "2.0", "method": "tasks/get", "params": {}},
        )
        assert missing_id.status_code == 400
        assert missing_id.json()["error"]["code"] == INVALID_REQUEST

        unknown = rpc(client, "tasks/unknown", {})
        assert unknown.status_code == 200
        assert unknown.json()["error"]["code"] == METHOD_NOT_FOUND

        push = rpc(client, "tasks/pushNotificationConfig/set", {"id": str(uuid4())})
        assert push.json()["error"]["code"] == PUSH_NOTIFICATION_NOT_SUPPORTED

        invalid = rpc(client, "message/send", {})
        assert invalid.json()["error"]["code"] == INVALID_PARAMS

        missing_task = rpc(client, "tasks/get", {"id": str(uuid4())})
        assert missing_task.json()["error"]["code"] == TASK_NOT_FOUND

        created = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？", blocking=True),
        ).json()["result"]
        forbidden = rpc(
            client,
            "tasks/get",
            {"id": created["id"]},
            authorization="Bearer other-token",
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == FORBIDDEN


def test_message_send_get_completed_artifacts_and_a2a_audit():
    """委派库存查询后返回 completed、工具产物与最终回答，审计来源为 a2a。"""
    with a2a_environment() as (client, _, audits, _):
        response = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？", blocking=True),
        )
        assert response.status_code == 200, response.text
        task = response.json()["result"]
        assert task["kind"] == "task"
        assert task["status"]["state"] == "completed"
        assert task["contextId"]
        assert task["metadata"]["source"] == "a2a"
        assert task["metadata"]["client"] == "采购审批助手 Agent"
        assert task["metadata"]["skillId"] == "inventory-status"
        assert task["metadata"]["model"] == "mock"
        assert len(task["history"]) >= 2
        assert task["status"]["message"]["role"] == "agent"
        # 无 Key 的演示实例必须显式给出执行模式提示，不能让客户端误以为是生产模型结果。
        notices = [
            artifact
            for artifact in task["artifacts"]
            if artifact["name"] == "执行提示"
        ]
        assert notices and "演示 Agent" in notices[0]["parts"][0]["text"]

        tool_artifacts = [
            artifact
            for artifact in task["artifacts"]
            if artifact["parts"][0]["kind"] == "data"
            and artifact["parts"][0]["data"].get("tool") == "get_inventory"
        ]
        assert tool_artifacts
        assert tool_artifacts[0]["parts"][0]["data"]["ok"] is True
        assert "token" not in json.dumps(tool_artifacts[0], ensure_ascii=False)
        text_artifacts = [
            artifact
            for artifact in task["artifacts"]
            if artifact["parts"][0]["kind"] == "text"
        ]
        assert text_artifacts
        assert "抗磨液压油" in text_artifacts[-1]["parts"][0]["text"]

        fetched = rpc(client, "tasks/get", {"id": task["id"], "historyLength": 1})
        fetched_task = fetched.json()["result"]
        assert fetched_task["id"] == task["id"]
        assert len(fetched_task["history"]) == 1
        assert len(fetched_task["artifacts"]) == len(task["artifacts"])

        logs = asyncio.run(audits.list(source="a2a", page_size=20))
        assert logs["items"]
        assert logs["items"][0]["tool_name"] == "get_inventory"
        assert logs["items"][0]["source"] == "a2a"
        assert logs["items"][0]["client"] == "采购审批助手 Agent"

        terminal_cancel = rpc(client, "tasks/cancel", {"id": task["id"]})
        assert terminal_cancel.json()["error"]["code"] == TASK_NOT_CANCELABLE


def test_no_permission_user_cannot_invoke_business_tools():
    """无业务权限的登录账号可以委派，但 A2A 不会绕过工具权限执行库存查询。"""
    with a2a_environment() as (client, transport, audits, _):
        task = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？", blocking=True),
            authorization="Bearer readonly-token",
        ).json()["result"]
        assert task["status"]["state"] == "completed"
        answer = task["artifacts"][-1]["parts"][0]["text"]
        assert "请先登录" in answer
        assert not any("/inventory/summary" in path for path in transport.calls)
        logs = asyncio.run(audits.list(source="a2a", page_size=20))
        assert not logs["items"]


def test_cross_department_business_rejection_is_visible_in_task():
    """跨部门库存查询由 NestJS 拒绝，任务保留工具错误而不是伪造查询结果。"""
    with a2a_environment() as (client, _, audits, _):
        task = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？", blocking=True),
            authorization="Bearer other-token",
        ).json()["result"]
        assert task["status"]["state"] == "completed"
        answer = task["artifacts"][-1]["parts"][0]["text"]
        assert "无权访问其他部门的库存数据" in answer
        logs = asyncio.run(audits.list(source="a2a", page_size=20))
        assert any(item["tool_name"] == "get_inventory" for item in logs["items"])


def test_message_stream_emits_status_and_artifact_events():
    """message/stream 先返回 Task 快照，再推送 status-update 与 artifact-update。"""
    with a2a_environment() as (client, _, _, _):
        payload = {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "message/stream",
            "params": message_payload("抗磨液压油库存还剩多少？"),
        }
        with client.stream(
            "POST",
            "/api/ai/a2a",
            headers={"Authorization": "Bearer admin-token"},
            json=payload,
        ) as response:
            assert response.status_code == 200
            events = [
                json.loads(line[6:])
                for line in response.iter_lines()
                if line.startswith("data: ")
            ]
        assert events
        assert all(item["jsonrpc"] == "2.0" and item["id"] == 9 for item in events)
        results = [item["result"] for item in events]
        assert results[0]["kind"] == "task"
        assert any(
            result.get("kind") == "status-update"
            and result.get("status", {}).get("state") == "working"
            for result in results
        )
        assert any(result.get("kind") == "artifact-update" for result in results)
        final = [
            result
            for result in results
            if result.get("kind") == "status-update" and result.get("final")
        ]
        assert final and final[-1]["status"]["state"] == "completed"


def test_cancel_running_task_and_unknown_skill_or_file_part():
    """运行中任务可取消；未知技能、文件 part 与超长消息被参数校验拒绝。"""
    with a2a_environment() as (client, _, _, runner):
        async def slow_stream(**_: Any):
            """延迟返回一次回答，给取消请求留出稳定窗口。"""
            await asyncio.sleep(0.5)
            yield "token", {"content": "延迟回答"}
            yield "done", {"stop_reason": "completed"}

        runner._stream = slow_stream  # type: ignore[method-assign]
        created = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？"),
        ).json()["result"]
        assert created["status"]["state"] in {"submitted", "working"}
        canceled = rpc(client, "tasks/cancel", {"id": created["id"]})
        assert canceled.status_code == 200, canceled.text
        assert canceled.json()["result"]["status"]["state"] == "canceled"
        assert wait_task(client, created["id"])["status"]["state"] == "canceled"

        bad_skill = rpc(
            client,
            "message/send",
            {
                **message_payload("查询库存"),
                "metadata": {"skillId": "unknown-skill"},
            },
        )
        assert bad_skill.json()["error"]["code"] == INVALID_PARAMS

        file_message = message_payload("分析附件")
        file_message["message"]["parts"] = [
            {"kind": "file", "file": {"uri": "https://example.com/a.pdf"}}
        ]
        file_result = rpc(client, "message/send", file_message)
        assert file_result.json()["error"]["code"] == CONTENT_TYPE_NOT_SUPPORTED

        too_long = rpc(
            client,
            "message/send",
            message_payload("库" * 9000),
        )
        assert too_long.json()["error"]["code"] == INVALID_PARAMS


def test_agent_error_marks_task_failed():
    """Agent 返回 error 事件时任务进入 failed，不伪造 completed。"""
    with a2a_environment() as (client, _, _, runner):
        async def failing_stream(**_: Any):
            """模拟模型或上游直接失败。"""
            yield "error", {"code": "agent_failed", "message": "模型调用失败"}
            yield "done", {"stop_reason": "agent_failed"}

        runner._stream = failing_stream  # type: ignore[method-assign]
        task = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？", blocking=True),
        ).json()["result"]
        assert task["status"]["state"] == "failed"
        assert task["metadata"]["error"]["code"] == "agent_failed"
        assert task["status"]["message"]["parts"][0]["text"]


def test_write_draft_becomes_input_required_without_exposing_token():
    """写入草案只进入 input-required，确认 token 不进入任务或产物。"""
    with a2a_environment() as (client, _, audits, _):
        task = rpc(
            client,
            "message/send",
            message_payload(
                "抗磨液压油库存还剩多少，不够的话帮我建一条采购申请，数量5",
                skill_id="procurement-policy-qa",
                blocking=True,
            ),
        ).json()["result"]
        assert task["status"]["state"] == "input-required"
        serialized = json.dumps(task, ensure_ascii=False)
        assert "confirmation_token" not in serialized
        assert '"token"' not in serialized
        assert "Web 界面" in task["status"]["message"]["parts"][0]["text"]
        draft_artifacts = [
            artifact
            for artifact in task["artifacts"]
            if artifact["parts"][0]["kind"] == "data"
            and artifact["parts"][0]["data"].get("tool")
            == "create_purchase_request_draft"
        ]
        assert draft_artifacts
        assert "token" not in json.dumps(draft_artifacts[0], ensure_ascii=False)

        resubscribe = rpc(client, "tasks/resubscribe", {"id": task["id"]})
        assert resubscribe.json()["error"]["code"] == UNSUPPORTED_OPERATION

        canceled = rpc(client, "tasks/cancel", {"id": task["id"]})
        assert canceled.json()["result"]["status"]["state"] == "canceled"

        logs = asyncio.run(audits.list(source="a2a", page_size=20))
        assert any(
            item["tool_name"] == "create_purchase_request_draft"
            for item in logs["items"]
        )


def test_resubscribe_terminal_task_is_rejected():
    """终态任务不再提供重新订阅，客户端应改用 tasks/get。"""
    with a2a_environment() as (client, _, _, _):
        task = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？", blocking=True),
        ).json()["result"]
        response = rpc(client, "tasks/resubscribe", {"id": task["id"]})
        assert response.json()["error"]["code"] == UNSUPPORTED_OPERATION


def _load_demo_module():
    """从源码路径加载演示脚本，避免 scripts 目录需要变成正式包。"""
    path = Path(__file__).resolve().parents[1] / "scripts" / "a2a_demo.py"
    spec = importlib.util.spec_from_file_location("a2a_demo_script", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_a2a_demo_script_reads_card_and_completes_delegation():
    """双 Agent 演示脚本通过 Agent Card 发现服务并轮询到 completed。"""
    demo = _load_demo_module()
    with a2a_environment() as (client, _, _, _):
        result = demo.run_demo(
            client,
            card_path="/.well-known/agent-card.json",
            token="Bearer admin-token",
            message="抗磨液压油库存还剩多少？",
            timeout=5.0,
        )
    assert result["task"]["status"]["state"] == "completed"
    assert result["card"]["protocolVersion"] == A2A_PROTOCOL_VERSION
    assert "抗磨液压油" in result["answer"]


def test_disabled_a2a_returns_404():
    """关闭开关后发现与调用端点均明确 404，不暴露半可用状态。"""
    with a2a_environment() as (client, _, _, _):
        app.state.settings = app.state.settings.model_copy(update={"a2a_enabled": False})
        assert client.get("/.well-known/agent-card.json").status_code == 404
        response = rpc(
            client,
            "message/send",
            message_payload("抗磨液压油库存还剩多少？"),
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == -32012
