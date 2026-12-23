"""A2A Agent Card 与 JSON-RPC/SSE 端点，复用现有登录会话和 Agent 执行链路。"""

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from langgraph.checkpoint.memory import MemorySaver

from app.a2a.bus import A2AEventBus
from app.a2a.card import build_agent_card
from app.a2a.executor import A2ATaskRunner
from app.a2a.protocol import (
    A2A_DISABLED,
    A2A_PROTOCOL_VERSION,
    FORBIDDEN,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_CANCEL,
    METHOD_GET,
    METHOD_NOT_FOUND,
    METHOD_RESUBSCRIBE,
    METHOD_SEND,
    METHOD_STREAM,
    PARSE_ERROR,
    PUSH_NOTIFICATION_NOT_SUPPORTED,
    TASK_NOT_CANCELABLE,
    TASK_NOT_FOUND,
    TERMINAL_STATES,
    UNAUTHENTICATED,
    UNSUPPORTED_OPERATION,
    JsonRpcError,
    error_payload,
    extract_message_text,
    new_message,
    parse_uuid,
    result_payload,
    status_update,
)
from app.a2a.store import A2ATaskStore, public_task
from app.services.business_api import BusinessAPI, BusinessError

logger = logging.getLogger(__name__)

# JSON-RPC 端点位于现有 AI 前缀下；Agent Card 独立挂在站点根路径。
router = APIRouter(prefix="/api/ai/a2a")
well_known_router = APIRouter()

# Agent Card 中公开的技能 ID，客户端通过 metadata.skillId 声明意图。
SKILL_IDS = frozenset(
    {"procurement-policy-qa", "purchase-request-status", "inventory-status"}
)


def _base_url(request: Request) -> str:
    """优先使用显式配置，否则按代理头与请求 Host 生成，不写死本机地址。"""
    configured = str(getattr(request.app.state.settings, "a2a_public_base_url", "") or "")
    if configured.strip():
        return configured.strip().rstrip("/")
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    proto = (forwarded_proto.split(",")[0] or request.url.scheme).strip()
    forwarded_host = request.headers.get("x-forwarded-host", "")
    host = (forwarded_host.split(",")[0] or request.headers.get("host", "")).strip()
    if not host:
        host = request.url.netloc
    return f"{proto}://{host}".rstrip("/")


def _card_response(request: Request, *, legacy: bool = False) -> Response:
    """生成带 ETag 与缓存头的公开 Agent Card；未启用时明确返回 404。"""
    settings = request.app.state.settings
    if not settings.a2a_enabled:
        return JSONResponse(
            {"error": "A2A 互操作端点未启用"},
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )
    card = build_agent_card(_base_url(request), settings.version)
    body = json.dumps(card, ensure_ascii=False, indent=2)
    etag = '"' + hashlib.sha256(body.encode("utf-8")).hexdigest()[:32] + '"'
    headers = {
        "Cache-Control": "public, max-age=300",
        "ETag": etag,
    }
    if legacy:
        headers["X-A2A-Legacy-Path"] = "agent-card.json"
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@well_known_router.get("/.well-known/agent-card.json", include_in_schema=False)
async def agent_card(request: Request) -> Response:
    """A2A 0.3.0 标准发现路径，任何客户端可匿名读取。"""
    return _card_response(request)


@well_known_router.get("/.well-known/agent.json", include_in_schema=False)
async def legacy_agent_card(request: Request) -> Response:
    """保留 0.2.x 旧路径别名，响应体与新路径一致。"""
    return _card_response(request, legacy=True)


def _error_response(
    request_id: Any,
    code: int,
    message: str,
    *,
    http_status: int = 200,
    data: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """把协议错误编码为 JSON-RPC 响应，并保留鉴权所需的 HTTP 状态。"""
    return JSONResponse(
        error_payload(request_id, code, message, data),
        status_code=http_status,
        headers=headers,
    )


async def _authenticate(
    request: Request,
    request_id: Any,
    authorization: str,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """复用 NestJS 登录会话解析当前用户；A2A 调用不允许匿名。"""
    if not authorization:
        return None, _error_response(
            request_id,
            UNAUTHENTICATED,
            "缺少 Authorization: Bearer 登录凭证，请先登录后再调用 A2A。",
            http_status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    business = BusinessAPI(request.app.state.http, request.app.state.settings.api_base_url)
    try:
        user = await business.session(authorization)
    except BusinessError as error:
        if error.status_code == 401 or error.code == "unauthorized":
            return None, _error_response(
                request_id,
                UNAUTHENTICATED,
                "登录凭证无效或已过期，请重新登录后再调用 A2A。",
                http_status=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        if error.status_code == 403:
            return None, _error_response(
                request_id,
                FORBIDDEN,
                "当前登录账号无权使用 A2A 采购助手。",
                http_status=403,
            )
        logger.warning("A2A 会话解析失败：%s", error.code, exc_info=True)
        return None, _error_response(
            request_id,
            INTERNAL_ERROR,
            "业务服务暂时不可用，无法校验 A2A 登录会话。",
            http_status=502,
        )
    if not str(user.get("id") or ""):
        return None, _error_response(
            request_id,
            UNAUTHENTICATED,
            "登录会话缺少用户标识，请重新登录。",
            http_status=401,
        )
    return user, None


def _components(request: Request) -> tuple[A2ATaskStore, A2AEventBus, A2ATaskRunner]:
    """延迟装配任务仓库、事件总线与执行器，便于测试替换为内存实现。"""
    store = getattr(request.app.state, "a2a_store", None)
    if store is None:
        store = A2ATaskStore(getattr(request.app.state, "pool", None))
        request.app.state.a2a_store = store
    bus = getattr(request.app.state, "a2a_bus", None)
    if bus is None:
        bus = A2AEventBus()
        request.app.state.a2a_bus = bus
    runner = getattr(request.app.state, "a2a_runner", None)
    if runner is None:
        runner = A2ATaskRunner(
            request.app.state.settings,
            request.app.state.http,
            getattr(request.app.state, "pool", None),
            request.app.state.confirmations,
            getattr(request.app.state, "checkpointer", None) or MemorySaver(),
            store,
            bus,
            audits=getattr(request.app.state, "audit_store", None),
            receipts=getattr(request.app.state, "receipt_store", None),
        )
        request.app.state.a2a_runner = runner
    return store, bus, runner


def _client_label(request: Request, params: dict[str, Any]) -> str:
    """从请求元数据或 User-Agent 记录调用方，仅用于审计展示。"""
    metadata = params.get("metadata")
    if isinstance(metadata, dict):
        name = metadata.get("clientName") or metadata.get("client")
        if isinstance(name, str) and name.strip():
            return name.strip()[:160]
    return (request.headers.get("user-agent") or "unknown-a2a-client")[:160]


def _skill_id(params: dict[str, Any]) -> str:
    """读取并校验客户端声明的技能；未知技能不做猜测执行。"""
    metadata = params.get("metadata")
    if not isinstance(metadata, dict):
        return ""
    raw = metadata.get("skillId")
    if raw is None:
        return ""
    if not isinstance(raw, str) or raw not in SKILL_IDS:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"未知 skillId：{raw}；可选：{', '.join(sorted(SKILL_IDS))}",
        )
    return raw


def _task_metadata(
    request: Request,
    params: dict[str, Any],
    client_label: str,
    skill_id: str,
) -> dict[str, Any]:
    """记录协议、调用方与模型模式，便于任务回查时解释执行环境。"""
    settings = request.app.state.settings
    return {
        "protocolVersion": A2A_PROTOCOL_VERSION,
        "transport": "JSONRPC",
        "source": "a2a",
        "client": client_label,
        "skillId": skill_id,
        "agentBackend": "langgraph",
        "model": settings.llm_model if settings.llm_configured else "mock",
        "useKnowledgeBase": settings.a2a_use_knowledge_base,
        "configuration": {
            key: value
            for key, value in (
                params.get("configuration")
                if isinstance(params.get("configuration"), dict)
                else {}
            ).items()
            if key in {"blocking", "historyLength", "acceptedOutputModes"}
        },
    }


def _authorize_task(user: dict[str, Any], record: dict[str, Any]) -> None:
    """任务默认仅本人可见；管理员或持有跨部门权限的角色可审计查看。"""
    user_id = str(user.get("id") or "")
    if record["user_id"] == user_id:
        return
    permissions = user.get("permissions")
    cross_department = (
        str(user.get("role") or "") == "admin"
        or (isinstance(permissions, (list, tuple, set, frozenset))
            and "data:all-departments" in permissions)
    )
    if cross_department:
        return
    raise JsonRpcError(
        FORBIDDEN,
        "当前账号无权访问其他账号或其他部门的 A2A 任务。",
        http_status=403,
    )


async def _load_task(
    request: Request,
    user: dict[str, Any],
    task_id: Any,
) -> dict[str, Any]:
    """校验任务号格式、存在性与访问范围，统一返回内部任务记录。"""
    parsed = parse_uuid(task_id)
    if parsed is None:
        raise JsonRpcError(INVALID_PARAMS, "任务 id 必须是 UUID。")
    store, _, _ = _components(request)
    record = await store.get(parsed)
    if record is None:
        raise JsonRpcError(TASK_NOT_FOUND, "A2A 任务不存在或已被清理。")
    _authorize_task(user, record)
    return record


def _blocking(params: dict[str, Any]) -> bool:
    """只有客户端显式配置 blocking=true 才等待终态，避免默认长连接占用。"""
    configuration = params.get("configuration")
    if not isinstance(configuration, dict):
        return False
    return configuration.get("blocking") is True


async def _dispatch(
    request: Request,
    user: dict[str, Any],
    authorization: str,
    method: str,
    params: dict[str, Any],
    request_id: Any,
) -> dict[str, Any] | StreamingResponse:
    """分发 A2A 0.3.0 核心方法；流式响应由路由层保持同一 JSON-RPC id。"""
    if method in {METHOD_SEND, METHOD_STREAM}:
        store, _, runner = _components(request)
        settings = request.app.state.settings
        query, task_id, context_id, message = extract_message_text(
            params, max_chars=settings.a2a_max_message_chars
        )
        client_label = _client_label(request, params)
        skill_id = _skill_id(params)
        if task_id:
            existing = await _load_task(request, user, task_id)
            if existing["state"] == "input-required":
                raise JsonRpcError(
                    UNSUPPORTED_OPERATION,
                    "任务正在等待 Web 界面人工确认，不能通过 A2A 追加消息；"
                    "请确认后新建任务，或直接使用 tasks/get 查看状态。",
                )
            raise JsonRpcError(
                UNSUPPORTED_OPERATION,
                "当前 A2A 实现不支持向已有任务追加消息；请创建新任务。",
            )
        else:
            task_id = str(uuid4())
            context_id = context_id or str(uuid4())
            record = await store.create(
                task_id=task_id,
                context_id=context_id,
                user=user,
                skill_id=skill_id,
                message=message,
                metadata=_task_metadata(request, params, client_label, skill_id),
            )

        await runner.start(
            task_id=task_id,
            query=query,
            authorization=authorization,
            user=user,
            client_label=client_label,
        )
        if method == METHOD_STREAM:
            return StreamingResponse(
                _stream_task_events(request, request_id, task_id),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        if _blocking(params):
            await runner.wait(task_id, settings.a2a_task_timeout_seconds)
        latest = await store.get(task_id) or record
        return public_task(latest)

    if method == METHOD_GET:
        store, _, _ = _components(request)
        record = await _load_task(request, user, params.get("id"))
        history_length = params.get("historyLength")
        if history_length is not None and (
            not isinstance(history_length, int) or history_length < 0
        ):
            raise JsonRpcError(INVALID_PARAMS, "historyLength 必须是非负整数。")
        return public_task(record, history_length)

    if method == METHOD_CANCEL:
        store, bus, runner = _components(request)
        record = await _load_task(request, user, params.get("id"))
        message = new_message(
            "agent",
            "任务已按客户端请求取消。",
            task_id=record["id"],
            context_id=record["context_id"],
        )
        status, canceled = await store.cancel(record["id"], message)
        if status == "missing":
            raise JsonRpcError(TASK_NOT_FOUND, "A2A 任务不存在或已被清理。")
        if status == "terminal" or canceled is None:
            raise JsonRpcError(TASK_NOT_CANCELABLE, "任务已进入终态，无法取消。")
        await runner.cancel(record["id"])
        event = status_update(
            record["id"],
            record["context_id"],
            "canceled",
            message=message,
            final=True,
        )
        seq = await store.add_event(record["id"], "status-update", event)
        await bus.publish(record["id"], {"seq": seq, "event": event})
        return public_task(canceled)

    if method == METHOD_RESUBSCRIBE:
        record = await _load_task(request, user, params.get("id"))
        if record["state"] in TERMINAL_STATES:
            raise JsonRpcError(
                UNSUPPORTED_OPERATION,
                "任务已进入终态，不能重新订阅；请直接调用 tasks/get。",
            )
        if record["state"] in {"input-required", "auth-required", "unknown"}:
            raise JsonRpcError(
                UNSUPPORTED_OPERATION,
                "任务正在等待人工处理，没有可继续消费的流；请使用 tasks/get 查看状态。",
            )
        return StreamingResponse(
            _stream_task_events(request, request_id, record["id"]),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    if method.startswith("tasks/pushNotificationConfig/"):
        raise JsonRpcError(
            PUSH_NOTIFICATION_NOT_SUPPORTED,
            "当前采购助手不支持 push notification，请改用 message/stream、"
            "tasks/resubscribe 或 tasks/get。",
        )

    raise JsonRpcError(METHOD_NOT_FOUND, f"A2A 不支持方法：{method}")


def _sse(payload: dict[str, Any]) -> str:
    """编码标准 JSON-RPC SSE data 帧，中文不转义便于客户端直接展示。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def _stream_task_events(
    request: Request,
    request_id: Any,
    task_id: str,
) -> AsyncIterator[str]:
    """先返回任务快照，再补发已落库事件并持续推送新事件，终态后结束连接。"""
    store, bus, _ = _components(request)
    record = await store.get(task_id)
    if record is None:
        yield _sse(error_payload(request_id, TASK_NOT_FOUND, "A2A 任务不存在。"))
        return
    yield _sse(result_payload(request_id, public_task(record)))
    if record["state"] in TERMINAL_STATES:
        final_seen = False
        for item in await store.list_events(task_id):
            event = item["payload"]
            yield _sse(result_payload(request_id, event))
            if event.get("kind") == "status-update" and event.get("final"):
                final_seen = True
        if final_seen:
            return
        final = status_update(
            task_id,
            record["context_id"],
            record["state"],
            message=record.get("status_message"),
            final=True,
        )
        yield _sse(result_payload(request_id, final))
        return

    queue = await bus.subscribe(task_id)
    seen_seqs: set[int] = set()
    final_sent = False
    try:
        for item in await store.list_events(task_id):
            seq = int(item.get("seq") or 0)
            seen_seqs.add(seq)
            event = item["payload"]
            yield _sse(result_payload(request_id, event))
            if event.get("kind") == "status-update" and event.get("final"):
                final_sent = True
                break
        while not final_sent:
            if await request.is_disconnected():
                return
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15)
            except TimeoutError:
                latest = await store.get(task_id)
                if latest and latest["state"] in TERMINAL_STATES:
                    final = status_update(
                        task_id,
                        latest["context_id"],
                        latest["state"],
                        message=latest.get("status_message"),
                        final=True,
                    )
                    yield _sse(result_payload(request_id, final))
                    return
                yield ": keep-alive\n\n"
                continue
            seq = int(item.get("seq") or 0)
            if seq and seq in seen_seqs:
                continue
            if seq:
                seen_seqs.add(seq)
            event = item["event"]
            yield _sse(result_payload(request_id, event))
            if event.get("kind") == "status-update" and event.get("final"):
                final_sent = True
    finally:
        with suppress(Exception):
            await bus.unsubscribe(task_id, queue)


async def _handle_post(request: Request) -> Response:
    """解析单条 JSON-RPC 请求，完成鉴权后分发；不接收批量数组。"""
    settings = request.app.state.settings
    if not settings.a2a_enabled:
        return _error_response(
            None,
            A2A_DISABLED,
            "A2A 互操作端点未启用，请设置 AI_A2A_ENABLED=true 后重启 AI 服务。",
            http_status=404,
        )
    authorization = request.headers.get("authorization", "")
    if not authorization:
        # 先拒绝匿名请求，避免未认证客户端通过畸形 JSON 探测协议解析细节。
        return _error_response(
            None,
            UNAUTHENTICATED,
            "缺少 Authorization: Bearer 登录凭证，请先登录后再调用 A2A。",
            http_status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    raw = await request.body()
    if not raw:
        return _error_response(None, INVALID_REQUEST, "A2A 请求体不能为空。", http_status=400)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _error_response(None, PARSE_ERROR, "请求体不是合法 JSON。", http_status=400)
    if not isinstance(payload, dict):
        return _error_response(
            None,
            INVALID_REQUEST,
            "A2A JSON-RPC 只接受单个对象，不支持批量数组。",
            http_status=400,
        )
    request_id = payload.get("id")
    if "id" not in payload:
        return _error_response(
            request_id,
            INVALID_REQUEST,
            "A2A 请求必须包含 JSON-RPC id。",
            http_status=400,
        )
    if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        return _error_response(
            request_id,
            INVALID_REQUEST,
            "JSON-RPC 请求必须包含 jsonrpc='2.0' 与 method。",
            http_status=400,
        )
    method = str(payload["method"])
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return _error_response(
            request_id,
            INVALID_PARAMS,
            "params 必须是 JSON 对象。",
            http_status=400,
        )
    user, auth_error = await _authenticate(request, request_id, authorization)
    if auth_error:
        return auth_error
    assert user is not None
    try:
        result = await _dispatch(
            request,
            user,
            authorization,
            method,
            params,
            request_id,
        )
    except JsonRpcError as error:
        return _error_response(
            request_id,
            error.code,
            error.message,
            http_status=error.http_status,
            data=error.data,
        )
    except Exception:
        logger.exception("A2A 请求执行失败：method=%s", method)
        return _error_response(
            request_id,
            INTERNAL_ERROR,
            "A2A 请求执行失败，请稍后重试。",
            http_status=500,
        )
    if isinstance(result, StreamingResponse):
        return result
    return JSONResponse(result_payload(request_id, result))


@router.post("", include_in_schema=False)
async def a2a_post(request: Request) -> Response:
    """A2A JSON-RPC 端点；所有方法都要求有效登录会话。"""
    return await _handle_post(request)


@router.get("", include_in_schema=False)
async def a2a_get() -> Response:
    """端点只接受 POST JSON-RPC，按 HTTP 语义提示允许的方法。"""
    return Response(status_code=405, headers={"Allow": "POST"})
