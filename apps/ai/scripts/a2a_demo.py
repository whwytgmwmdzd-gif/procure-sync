"""A2A 双 Agent 演示：采购审批助手作为客户端发现 Agent Card、委派并轮询任务。"""

import argparse
import asyncio
import json
import socket
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import uvicorn
from fastapi import FastAPI, Request
from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

# 直接从源码目录导入，脚本无需安装服务包。
AI_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AI_ROOT))

from app.a2a.bus import A2AEventBus  # noqa: E402
from app.a2a.executor import A2ATaskRunner  # noqa: E402
from app.a2a.store import A2ATaskStore  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import app as ai_app  # noqa: E402
from app.services.confirmations import ConfirmationStore  # noqa: E402
from app.services.tool_audit import ToolAuditStore, configure_audit_store  # noqa: E402
from app.services.tool_receipts import (  # noqa: E402
    ToolReceiptStore,
    configure_receipt_store,
)
from app.tools.settings import ToolSettingsStore, configure_tool_settings  # noqa: E402

# 终端统一 UTF-8，避免 Windows 默认代码页让中文演示结果乱码。
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
# 临时 uvicorn 实例必须使用 Selector 事件循环，避免 psycopg/异步工具在 Windows 报错。
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

TERMINAL_STATES = {"completed", "failed", "canceled", "rejected"}


def _bearer(token: str) -> str:
    """允许传入原始令牌或完整 Authorization 头，统一成 Bearer 形式。"""
    value = token.strip()
    if not value:
        raise ValueError("A2A 调用必须提供登录令牌")
    return value if value.lower().startswith("bearer ") else f"Bearer {value}"


def _rpc(
    client: httpx.Client,
    endpoint: str,
    token: str,
    method: str,
    params: dict[str, Any],
    request_id: int,
) -> dict[str, Any]:
    """发送单条 A2A JSON-RPC 请求，协议错误直接转为演示失败。"""
    response = client.post(
        endpoint,
        headers={"Authorization": _bearer(token), "Content-Type": "application/json"},
        json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
    )
    try:
        body = response.json()
    except ValueError:
        raise RuntimeError(f"{method} 返回非 JSON 响应：HTTP {response.status_code}") from None
    if "error" in body:
        error = body["error"]
        raise RuntimeError(
            f"{method} 失败（HTTP {response.status_code}，{error.get('code')}）："
            f"{error.get('message')}"
        )
    if response.status_code >= 400:
        raise RuntimeError(f"{method} 返回 HTTP {response.status_code}")
    return body


def fetch_agent_card(client: httpx.Client, card_path: str) -> dict[str, Any]:
    """读取公开 Agent Card，并校验最小发现字段。"""
    response = client.get(card_path)
    if response.status_code != 200:
        raise RuntimeError(f"Agent Card 读取失败：HTTP {response.status_code}")
    card = response.json()
    for field in ("protocolVersion", "name", "url", "capabilities", "skills"):
        if field not in card:
            raise RuntimeError(f"Agent Card 缺少字段：{field}")
    if not card["capabilities"].get("streaming"):
        raise RuntimeError("Agent Card 未声明 streaming 能力")
    return card


def _endpoint_from_card(card: dict[str, Any]) -> str:
    """从 Agent Card 的 url 取 JSON-RPC 路径，完整地址由 HTTP 客户端基址决定。"""
    parsed = urlsplit(str(card.get("url") or ""))
    if not parsed.path:
        raise RuntimeError("Agent Card 的 url 缺少 JSON-RPC 路径")
    return parsed.path


def _message_params(text: str, skill_id: str) -> dict[str, Any]:
    """构造与 Agent Card 技能对应的用户消息和调用元数据。"""
    return {
        "message": {
            "kind": "message",
            "role": "user",
            "parts": [{"kind": "text", "text": text}],
            "messageId": str(uuid4()),
        },
        "metadata": {
            "skillId": skill_id,
            "clientName": "采购审批助手 Agent",
        },
        "configuration": {"blocking": False},
    }


def extract_answer(task: dict[str, Any]) -> str:
    """优先读取助手回复产物，避免把执行提示混进最终回答；缺失时退回状态消息。"""
    artifacts = task.get("artifacts") or []
    preferred = [
        artifact for artifact in artifacts if artifact.get("name") == "助手回复"
    ]
    texts: list[str] = []
    for artifact in preferred or artifacts:
        for part in artifact.get("parts") or []:
            if part.get("kind") == "text" and part.get("text"):
                texts.append(str(part["text"]))
    if texts:
        return "\n".join(texts)
    message = (task.get("status") or {}).get("message") or {}
    return "\n".join(
        str(part.get("text") or "")
        for part in message.get("parts") or []
        if part.get("kind") == "text"
    )


def poll_task(
    client: httpx.Client,
    endpoint: str,
    token: str,
    task_id: str,
    *,
    timeout: float,
    interval: float = 0.2,
) -> dict[str, Any]:
    """按 tasks/get 轮询到终态，打印状态变化但不输出阶段性重复内容。"""
    deadline = time.time() + timeout
    last_state = ""
    request_id = 100
    latest: dict[str, Any] = {}
    while time.time() < deadline:
        request_id += 1
        latest = _rpc(
            client,
            endpoint,
            token,
            "tasks/get",
            {"id": task_id, "historyLength": 20},
            request_id,
        )["result"]
        state = str((latest.get("status") or {}).get("state") or "")
        if state != last_state:
            print(f"[client] 任务 {task_id} 状态：{state}")
            last_state = state
        if state in TERMINAL_STATES:
            return latest
        time.sleep(interval)
    return latest


def consume_stream(
    client: httpx.Client,
    endpoint: str,
    token: str,
    params: dict[str, Any],
    *,
    request_id: int = 1,
) -> list[dict[str, Any]]:
    """消费 message/stream 的 SSE data 帧，返回全部 JSON-RPC 结果。"""
    results: list[dict[str, Any]] = []
    with client.stream(
        "POST",
        endpoint,
        headers={"Authorization": _bearer(token), "Accept": "text/event-stream"},
        json={"jsonrpc": "2.0", "id": request_id, "method": "message/stream", "params": params},
    ) as response:
        if response.status_code != 200:
            raise RuntimeError(f"message/stream 返回 HTTP {response.status_code}")
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            body = json.loads(line[6:])
            if "error" in body:
                raise RuntimeError(f"message/stream 错误：{body['error']}")
            results.append(body["result"])
    return results


def run_demo(
    client: httpx.Client,
    *,
    card_path: str,
    token: str,
    message: str,
    skill_id: str = "inventory-status",
    stream: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """执行一次真实 A2A 委派，返回卡片、任务与最终回答供测试与人工核对。"""
    print(f"[client] 读取 Agent Card：{card_path}")
    card = fetch_agent_card(client, card_path)
    print(f"[client] 发现 Agent：{card['name']} / A2A {card['protocolVersion']}")
    print(f"[client] 技能：{', '.join(skill['id'] for skill in card['skills'])}")
    endpoint = _endpoint_from_card(card)
    params = _message_params(message, skill_id)
    print(f"[client] 委派任务：{message}")
    if stream:
        results = consume_stream(client, endpoint, token, params)
        task = next((item for item in results if item.get("kind") == "task"), None)
        if task is None:
            raise RuntimeError("message/stream 未返回 Task 快照")
        task = poll_task(
            client,
            endpoint,
            token,
            task["id"],
            timeout=timeout,
        )
    else:
        created = _rpc(client, endpoint, token, "message/send", params, 1)["result"]
        task = poll_task(
            client,
            endpoint,
            token,
            created["id"],
            timeout=timeout,
        )
    answer = extract_answer(task)
    return {"card": card, "task": task, "answer": answer}


def build_fake_business() -> FastAPI:
    """构造最小 NestJS 替代服务，供离线演示完成真实工具调用。"""
    business = FastAPI(title="A2A demo business")

    @business.get("/api/auth/session")
    async def session(request: Request) -> dict[str, Any]:
        """只接受演示令牌，返回采购部管理员会话。"""
        if request.headers.get("authorization") != "Bearer demo-token":
            return {"message": "登录已失效"}
        return {
            "id": "demo-admin",
            "displayName": "演示管理员",
            "role": "admin",
            "department": "采购部",
        }

    @business.get("/api/inventory/summary")
    async def inventory() -> dict[str, Any]:
        """返回一条低于安全库存的物料，验证工具结果产物。"""
        return {
            "items": [
                {
                    "materialId": "mat-demo",
                    "code": "MAT-DEMO",
                    "name": "抗磨液压油",
                    "spec": "46#",
                    "unit": "桶",
                    "status": "enabled",
                    "balance": 1,
                    "pendingInbound": 0,
                    "projectedBalance": 1,
                    "safetyStock": 10,
                    "belowSafety": True,
                    "shortage": 9,
                    "projectedBelowSafety": True,
                    "suggestedPurchase": 9,
                }
            ]
        }

    return business


def _free_port() -> int:
    """申请临时端口，避免占用正在运行的本机服务。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_port(port: int, timeout: float = 15.0) -> None:
    """等待临时服务开始监听。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"临时服务端口 {port} 未在 {timeout} 秒内启动")


def _start_server(
    target: FastAPI,
    port: int,
    *,
    lifespan: str = "auto",
) -> tuple[uvicorn.Server, threading.Thread]:
    """后台线程启动 uvicorn，返回服务与线程用于退出清理。"""
    server = uvicorn.Server(
        uvicorn.Config(
            target,
            host="127.0.0.1",
            port=port,
            log_level="error",
            access_log=False,
            lifespan=lifespan,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_port(port)
    return server, thread


def _configure_temp_ai(business_port: int, ai_port: int) -> httpx.AsyncClient:
    """在启动 uvicorn 前装配内存任务、mock Agent 与演示业务服务，不触达真实数据库。"""
    settings = Settings(
        a2a_enabled=True,
        a2a_public_base_url=f"http://127.0.0.1:{ai_port}",
        a2a_use_knowledge_base=False,
        llm_api_key=SecretStr(""),
        api_base_url=f"http://127.0.0.1:{business_port}/api",
        version="0.1.0",
    )
    store = A2ATaskStore(None)
    bus = A2AEventBus()
    audits = ToolAuditStore()
    receipts = ToolReceiptStore()
    configure_audit_store(audits)
    configure_receipt_store(receipts)
    configure_tool_settings(ToolSettingsStore())
    http = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10))
    ai_app.state.settings = settings
    ai_app.state.http = http
    ai_app.state.pool = None
    ai_app.state.confirmations = ConfirmationStore(300)
    ai_app.state.checkpointer = MemorySaver()
    ai_app.state.receipt_store = receipts
    ai_app.state.audit_store = audits
    ai_app.state.a2a_store = store
    ai_app.state.a2a_bus = bus
    # 演示实例不读写真实数据库，工具运行时显式使用内存回执与审计。
    ai_app.state.a2a_runner = A2ATaskRunner(
        settings,
        http,
        None,
        ai_app.state.confirmations,
        ai_app.state.checkpointer,
        store,
        bus,
        audits=audits,
        receipts=receipts,
    )
    return http


def main(argv: list[str] | None = None) -> int:
    """解析参数；无 --base-url 时自动启动隔离的临时双服务演示。"""
    parser = argparse.ArgumentParser(description="A2A 双 Agent 采购查询演示")
    parser.add_argument("--base-url", help="已部署 AI 服务地址，例如 http://127.0.0.1:8000")
    parser.add_argument("--card-path", default="/.well-known/agent-card.json")
    parser.add_argument("--token", help="NestJS 登录 Bearer 令牌；离线演示默认 demo-token")
    parser.add_argument(
        "--message",
        default="抗磨液压油库存还剩多少？",
        help="委派给采购助手的问题",
    )
    parser.add_argument(
        "--skill-id",
        default="inventory-status",
        choices=["inventory-status", "purchase-request-status", "procurement-policy-qa"],
    )
    parser.add_argument("--stream", action="store_true", help="使用 message/stream 消费 SSE")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args(argv)

    business_server = business_thread = ai_server = ai_thread = None
    ai_http: httpx.AsyncClient | None = None
    try:
        if args.base_url:
            if not args.token:
                parser.error("连接已部署服务时必须提供 --token 或 PROCURE_A2A_TOKEN")
            base_url = args.base_url.rstrip("/")
            token = args.token
        else:
            business_port = _free_port()
            ai_port = _free_port()
            business = build_fake_business()
            business_server, business_thread = _start_server(business, business_port)
            # 关闭自动 lifespan 后手动装配依赖，演示实例与真实数据库完全隔离。
            ai_http = _configure_temp_ai(business_port, ai_port)
            ai_server, ai_thread = _start_server(ai_app, ai_port, lifespan="off")
            base_url = f"http://127.0.0.1:{ai_port}"
            token = args.token or "demo-token"
            print(f"[demo] 临时 AI 实例：{base_url}（mock Agent + 内存任务）")

        with httpx.Client(base_url=base_url, timeout=args.timeout + 10) as client:
            result = run_demo(
                client,
                card_path=args.card_path,
                token=token,
                message=args.message,
                skill_id=args.skill_id,
                stream=args.stream,
                timeout=args.timeout,
            )
        task = result["task"]
        print(f"[client] 最终状态：{task['status']['state']}")
        print(f"[client] 任务 ID：{task['id']} 上下文 ID：{task['contextId']}")
        for artifact in task.get("artifacts") or []:
            text = " ".join(
                str(part.get("text") or json.dumps(part.get("data"), ensure_ascii=False))
                for part in artifact.get("parts") or []
            )
            print(f"[client] 产物 {artifact.get('name')}：{text[:300]}")
        print("[client] 回答：")
        print(result["answer"])
        return 0 if task["status"]["state"] == "completed" else 1
    finally:
        for server in (ai_server, business_server):
            if server is not None:
                server.should_exit = True
        for thread in (ai_thread, business_thread):
            if thread is not None:
                thread.join(timeout=5)
        if ai_http is not None:
            # 临时实例的异步客户端归属已退出的 uvicorn 事件循环，跨循环关闭只会掩盖演示结果。
            with suppress(Exception):
                asyncio.run(ai_http.aclose())


if __name__ == "__main__":
    raise SystemExit(main())
