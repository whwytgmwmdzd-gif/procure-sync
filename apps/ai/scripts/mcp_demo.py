"""MCP 客户端联调脚本：initialize → tools/list → 只读工具 → 写工具确认。"""

import argparse
import json
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Request
from pydantic import SecretStr

# 直接从源码目录导入，脚本无需安装服务包。
AI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AI_ROOT))

from app.config import Settings  # noqa: E402
from app.mcp.protocol import MCP_PROTOCOL_VERSION  # noqa: E402
from app.mcp.sessions import McpSessionStore  # noqa: E402
from app.routers.mcp import router as mcp_router  # noqa: E402
from app.services.confirmations import ConfirmationStore  # noqa: E402
from app.services.tool_audit import ToolAuditStore, configure_audit_store  # noqa: E402
from app.services.tool_receipts import (  # noqa: E402
    ToolReceiptStore,
    configure_receipt_store,
)
from app.tools.settings import (  # noqa: E402
    ToolSettingsStore,
    configure_tool_settings,
)

# 终端统一 UTF-8，避免 Windows 默认代码页让中文演示结果乱码。
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


class JsonRpcClient:
    """最小 MCP JSON-RPC 客户端，支持 Streamable HTTP 会话头。"""

    def __init__(self, base_url: str, token: str):
        """保存端点与 Bearer 令牌，初始化请求序号。"""
        self.base_url = base_url
        self.token = token
        self.session_id = ""
        self.request_id = 0
        self.http = httpx.Client(timeout=30.0)

    def close(self) -> None:
        """释放 HTTP 连接。"""
        self.http.close()

    def _headers(self) -> dict[str, str]:
        """返回认证、会话与协议版本请求头。"""
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """发送带 id 的 JSON-RPC 请求并返回完整响应对象。"""
        self.request_id += 1
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self.request_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        response = self.http.post(self.base_url, headers=self._headers(), json=payload)
        session_id = response.headers.get("Mcp-Session-Id", "")
        if session_id:
            self.session_id = session_id
        body = response.json()
        if response.status_code >= 400 and "error" in body:
            raise RuntimeError(
                f"{method} HTTP {response.status_code}: "
                f"{body['error'].get('message') or body['error']}"
            )
        if "error" in body:
            raise RuntimeError(f"{method} 失败：{body['error']}")
        return body

    def notify(self, method: str, params: dict[str, Any] | None = None) -> int:
        """发送 JSON-RPC 通知，按规范期望 202。"""
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        response = self.http.post(self.base_url, headers=self._headers(), json=payload)
        return response.status_code


def _free_port() -> int:
    """申请一个临时空闲端口供 mock 服务使用。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_port(port: int, timeout: float = 10.0) -> None:
    """等待临时服务开始监听，避免客户端过早连接。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"临时服务端口 {port} 未在 {timeout} 秒内启动")


def _start_server(app: FastAPI, port: int) -> uvicorn.Server:
    """在后台线程启动 uvicorn，返回可设置 should_exit 的服务实例。"""
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="error",
            access_log=False,
        )
    )
    threading.Thread(target=server.run, daemon=True).start()
    _wait_port(port)
    return server


def build_fake_business(posted: list[dict[str, Any]]) -> FastAPI:
    """构造最小 NestJS 替代服务，供 mock 模式完成真实工具链路。"""
    app = FastAPI(title="MCP demo business")

    @app.get("/api/auth/session")
    async def session(request: Request) -> dict[str, Any]:
        """固定返回演示管理员会话。"""
        if request.headers.get("authorization") != "Bearer demo-token":
            return {"message": "登录已失效"}
        return {
            "id": "demo-admin",
            "displayName": "演示管理员",
            "role": "admin",
            "department": "采购部",
        }

    @app.get("/api/inventory/summary")
    async def inventory() -> dict[str, Any]:
        """返回一条低于安全库存的物料，验证库存工具。"""
        return {
            "items": [
                {
                    "materialId": "mat-demo",
                    "code": "MAT-DEMO",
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
        }

    @app.get("/api/suppliers")
    async def suppliers() -> dict[str, Any]:
        """返回一条启用供应商，验证供应商工具。"""
        return {
            "items": [
                {
                    "id": "supplier-demo",
                    "code": "SUP-DEMO",
                    "name": "演示供应商",
                    "status": "enabled",
                }
            ]
        }

    @app.get("/api/materials/mat-demo")
    async def material() -> dict[str, Any]:
        """返回写工具校验所需物料。"""
        return {"id": "mat-demo", "code": "MAT-DEMO", "name": "抗磨液压油", "unit": "桶"}

    @app.post("/api/purchase-requests")
    async def create_request(request: Request) -> dict[str, Any]:
        """记录确认后的写入，证明首次 tools/call 没有落库。"""
        payload = await request.json()
        posted.append(payload)
        return {
            "id": "request-demo",
            "requestNo": "PR-MCP-DEMO-001",
            "status": "submitted",
        }

    return app


def build_mcp_app(business_port: int, audits: ToolAuditStore) -> FastAPI:
    """构造仅含 MCP 路由的临时 AI 实例，不连接真实数据库。"""
    app = FastAPI(title="MCP demo server")
    settings = Settings(
        mcp_enabled=True,
        agent_backend="python",
        llm_api_key=SecretStr(""),
        api_base_url=f"http://127.0.0.1:{business_port}/api",
        version="mcp-demo",
    )
    app.state.settings = settings
    app.state.http = httpx.AsyncClient(timeout=15.0)
    app.state.pool = None
    app.state.confirmations = ConfirmationStore(300)
    app.state.receipt_store = ToolReceiptStore()
    app.state.audit_store = audits
    app.state.mcp_sessions = McpSessionStore(1800, 32)
    configure_receipt_store(app.state.receipt_store)
    configure_audit_store(audits)
    configure_tool_settings(ToolSettingsStore())
    app.include_router(mcp_router)
    return app


def login(args: argparse.Namespace) -> str:
    """优先使用显式 token；否则用账号密码调用 NestJS 登录接口换取 token。"""
    if args.token:
        return args.token
    if not args.username or not args.password:
        raise SystemExit("live 模式需要 --token，或同时提供 --username 与 --password。")
    response = httpx.post(
        f"{args.api_base_url.rstrip('/')}/auth/login",
        json={"username": args.username, "password": args.password},
        timeout=15.0,
    )
    response.raise_for_status()
    body = response.json()
    token = body.get("accessToken") or (body.get("data") or {}).get("accessToken")
    if not token:
        raise SystemExit("登录成功但响应中没有 accessToken。")
    return str(token)


def run_flow(
    client: JsonRpcClient,
    *,
    confirm_write: bool,
    posted: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """执行完整 MCP 演示流程并返回可验证摘要。"""
    steps: list[dict[str, Any]] = []
    init = client.request(
        "initialize",
        {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "procure-sync-mcp-demo", "version": "1.0"},
        },
    )
    steps.append(
        {
            "method": "initialize",
            "protocolVersion": init["result"]["protocolVersion"],
            "server": init["result"]["serverInfo"],
            "session": client.session_id,
        }
    )
    status = client.notify("notifications/initialized")
    steps.append({"method": "notifications/initialized", "http_status": status})

    listed = client.request("tools/list")
    tools = listed["result"]["tools"]
    steps.append(
        {
            "method": "tools/list",
            "count": len(tools),
            "tools": [tool["name"] for tool in tools],
        }
    )

    inventory = client.request(
        "tools/call", {"name": "get_inventory", "arguments": {"material_name": "抗磨液压油"}}
    )
    inventory_result = inventory["result"]
    steps.append(
        {
            "method": "tools/call:get_inventory",
            "isError": inventory_result["isError"],
            "items": inventory_result["structuredContent"]["data"]["items"],
        }
    )

    suppliers = client.request(
        "tools/call", {"name": "list_suppliers", "arguments": {}}
    )
    supplier_result = suppliers["result"]
    steps.append(
        {
            "method": "tools/call:list_suppliers",
            "isError": supplier_result["isError"],
            "items": supplier_result["structuredContent"]["data"]["items"],
        }
    )

    draft = client.request(
        "tools/call",
        {
            "name": "create_purchase_request_draft",
            "arguments": {
                "items": [{"material_id": "mat-demo", "quantity": 2, "unit_price": 12}],
                "remark": "MCP 演示创建申请",
            },
        },
    )
    draft_result = draft["result"]
    if draft_result["isError"]:
        raise RuntimeError(f"写工具草案失败：{draft_result['structuredContent']}")
    token = draft_result["structuredContent"]["confirmation"]["token"]
    steps.append(
        {
            "method": "tools/call:create_purchase_request_draft",
            "status": draft_result["structuredContent"]["status"],
            "draft": draft_result["structuredContent"]["data"]["draft"],
            "token_prefix": token[:8] + "…",
            "posted_before_confirm": len(posted or []),
        }
    )
    if not confirm_write:
        steps.append(
            {
                "method": "confirm",
                "skipped": True,
                "reason": "live 模式默认不执行真实写库；确认无误后加 --confirm-write。",
            }
        )
        return {"ok": True, "steps": steps}

    confirmed = client.request(
        "tools/call",
        {"name": "create_purchase_request_draft", "arguments": {"confirmation_token": token}},
    )
    confirmed_result = confirmed["result"]
    steps.append(
        {
            "method": "tools/call:confirm",
            "isError": confirmed_result["isError"],
            "result": confirmed_result["structuredContent"].get("data"),
            "posted_after_confirm": len(posted or []),
        }
    )

    replay = client.request(
        "tools/call",
        {"name": "create_purchase_request_draft", "arguments": {"confirmation_token": token}},
    )
    replay_result = replay["result"]
    steps.append(
        {
            "method": "tools/call:replay",
            "isError": replay_result["isError"],
            "error": replay_result["structuredContent"].get("error"),
        }
    )
    ok = (
        not inventory_result["isError"]
        and not supplier_result["isError"]
        and not confirmed_result["isError"]
        and replay_result["isError"]
    )
    return {"ok": ok, "steps": steps}


def run_mock(args: argparse.Namespace) -> dict[str, Any]:
    """启动临时 mock 业务与 MCP 实例，完成全链路并输出审计摘要。"""
    posted: list[dict[str, Any]] = []
    audits = ToolAuditStore()
    business_port = args.business_port or _free_port()
    mcp_port = args.mcp_port or _free_port()
    business_server = _start_server(build_fake_business(posted), business_port)
    mcp_app = build_mcp_app(business_port, audits)
    mcp_server = _start_server(mcp_app, mcp_port)
    client = JsonRpcClient(
        f"http://127.0.0.1:{mcp_port}/api/ai/mcp",
        "demo-token",
    )
    try:
        summary = run_flow(client, confirm_write=not args.skip_confirm_write, posted=posted)
    finally:
        client.close()
        mcp_server.should_exit = True
        business_server.should_exit = True
    summary["posted"] = posted
    summary["audit"] = [
        {
            "source": item["source"],
            "client": item["client"],
            "tool": item["tool_name"],
            "action": item["action"],
            "status": item["result_status"],
            "allowed": item["allowed"],
            "confirmed_by": item["confirmed_by"],
            "run_id": item["run_id"],
        }
        for item in asyncio_records(audits)
    ]
    # 审计必须全部来自 MCP，且确认动作被标记为成功。
    confirm_audited = any(
        item["action"] == "confirm_write" and item["status"] == "succeeded"
        for item in summary["audit"]
    )
    summary["audit_ok"] = bool(summary["audit"]) and all(
        item["source"] == "mcp" for item in summary["audit"]
    ) and (confirm_audited or args.skip_confirm_write)
    return summary


def asyncio_records(store: ToolAuditStore) -> list[dict[str, Any]]:
    """同步读取内存审计仓库，便于脚本输出。"""
    import asyncio

    return asyncio.run(store.list(page_size=100))["items"]


def main() -> int:
    """解析命令行并运行 mock 或 live 演示，异常时返回非零退出码。"""
    parser = argparse.ArgumentParser(description="采购协同 MCP 客户端演示")
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/ai/mcp")
    parser.add_argument("--api-base-url", default="http://127.0.0.1:3000/api")
    parser.add_argument("--token", default="", help="live 模式 Bearer token")
    parser.add_argument("--username", default="", help="live 模式登录账号")
    parser.add_argument("--password", default="", help="live 模式登录密码")
    parser.add_argument(
        "--confirm-write",
        action="store_true",
        help="live 模式允许确认写入；默认只演示待确认草案",
    )
    parser.add_argument(
        "--skip-confirm-write",
        action="store_true",
        help="mock 模式也跳过确认写入",
    )
    parser.add_argument("--business-port", type=int, default=0, help="mock 业务端口，0 自动分配")
    parser.add_argument("--mcp-port", type=int, default=0, help="临时 MCP 端口，0 自动分配")
    args = parser.parse_args()
    try:
        if args.mode == "mock":
            summary = run_mock(args)
        else:
            token = login(args)
            client = JsonRpcClient(args.base_url, token)
            try:
                summary = run_flow(client, confirm_write=args.confirm_write)
            finally:
                client.close()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if not summary.get("ok") or summary.get("audit_ok") is False:
            return 1
        return 0
    except Exception as error:  # noqa: BLE001
        print(f"MCP 演示失败：{type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
