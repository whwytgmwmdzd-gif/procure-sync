"""MCP Streamable HTTP 端点：鉴权、会话、JSON-RPC 分发与确认写入。"""

import json
import logging
import time
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.agent.runtime import build_graph_runtime
from app.mcp.protocol import (
    FORBIDDEN,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    MCP_DISABLED,
    MCP_PROTOCOL_VERSION,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SESSION_REQUIRED,
    SUPPORTED_PROTOCOL_VERSIONS,
    UNAUTHORIZED,
    JsonRpcError,
    error_payload,
    result_payload,
    tool_descriptor,
)
from app.mcp.sessions import McpSession, McpSessionStore
from app.routers.api import execute_confirmed_write, record_confirmation_audit
from app.services.business_api import BusinessAPI, BusinessError
from app.services.tool_audit import get_audit_store
from app.services.tool_receipts import get_receipt_store
from app.tools.handlers import HANDLERS
from app.tools.permissions import (
    APPROVAL_APPROVE,
    APPROVAL_REJECT,
    PURCHASE_REQUEST_CREATE,
    permissions_for_user,
)
from app.tools.registry import build_registry
from app.tools.runtime import ToolExecution
from app.tools.settings import get_tool_settings_store

logger = logging.getLogger(__name__)

# MCP 端点挂在现有 AI 前缀下，浏览器、Cursor、Claude Desktop 与 n8n 共用同一路径。
router = APIRouter(prefix="/api/ai/mcp")


def _error_response(
    request_id: Any,
    code: int,
    message: str,
    *,
    http_status: int = 200,
    data: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """把协议错误编码为 JSON-RPC 响应，并保留需要客户端处理的 HTTP 状态。"""
    return JSONResponse(
        error_payload(request_id, code, message, data),
        status_code=http_status,
        headers=headers,
    )


def _session_headers(session: McpSession) -> dict[str, str]:
    """返回会话与版本响应头，客户端后续请求需回传 Mcp-Session-Id。"""
    return {
        "Mcp-Session-Id": session.id,
        "MCP-Protocol-Version": session.protocol_version,
        "Cache-Control": "no-store",
    }


def _sessions(request: Request) -> McpSessionStore:
    """延迟创建进程内会话仓库，便于测试与本地演示注入临时实例。"""
    existing = getattr(request.app.state, "mcp_sessions", None)
    if existing is not None:
        return existing
    settings = request.app.state.settings
    created = McpSessionStore(
        ttl_seconds=settings.mcp_session_ttl_seconds,
        max_sessions=settings.mcp_max_sessions,
    )
    request.app.state.mcp_sessions = created
    return created


def _client_label(session: McpSession) -> str:
    """把客户端名称与版本合并为审计展示文本。"""
    if session.client_version:
        return f"{session.client_name}/{session.client_version}"[:160]
    return session.client_name[:160]


def _check_origin(request: Request) -> JsonRpcError | None:
    """按 MCP 安全要求校验浏览器 Origin；无 Origin 的桌面客户端直接放行。"""
    origin = request.headers.get("origin", "")
    if not origin:
        return None
    allowed = request.app.state.settings.mcp_origin_allowlist
    if origin not in allowed:
        return JsonRpcError(
            FORBIDDEN,
            f"MCP 不允许来源 {origin}，请在 AI_MCP_ALLOWED_ORIGINS 中添加。",
            http_status=403,
        )
    return None


async def _authenticate(
    request: Request, request_id: Any, authorization: str
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """复用 NestJS 登录会话解析当前用户，未认证时返回规范 401。"""
    if not authorization:
        return None, _error_response(
            request_id,
            UNAUTHORIZED,
            "缺少 Authorization: Bearer 登录凭证，MCP 请求必须先登录。",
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
                UNAUTHORIZED,
                "登录凭证无效或已过期，请重新登录后再连接 MCP。",
                http_status=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        if error.status_code == 403:
            return None, _error_response(
                request_id,
                FORBIDDEN,
                "当前登录账号无权使用 MCP 工具平台。",
                http_status=403,
            )
        logger.warning("MCP 会话解析失败：%s", error.code, exc_info=True)
        return None, _error_response(
            request_id,
            INTERNAL_ERROR,
            "业务服务暂时不可用，无法校验 MCP 登录会话。",
            http_status=502,
        )
    return user, None


async def _require_session(
    request: Request,
    request_id: Any,
    user: dict[str, Any],
    authorization: str,
) -> tuple[McpSession | None, JSONResponse | None]:
    """校验 Mcp-Session-Id 归属与登录凭据，缺失时按规范提示重新 initialize。"""
    session_id = request.headers.get("mcp-session-id", "")
    session = await _sessions(request).get(session_id)
    if session is None:
        return None, _error_response(
            request_id,
            SESSION_REQUIRED,
            "MCP 会话不存在或已过期，请重新调用 initialize。",
            http_status=404,
        )
    if session.user_id != str(user.get("id") or ""):
        return None, _error_response(
            request_id,
            FORBIDDEN,
            "MCP 会话属于其他账号，请重新 initialize。",
            http_status=403,
        )
    if not _sessions(request).authorization_matches(session, authorization):
        return None, _error_response(
            request_id,
            UNAUTHORIZED,
            "MCP 会话绑定的登录凭证已变化，请使用当前凭证重新 initialize。",
            http_status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return session, None


def _build_runtime(
    request: Request,
    authorization: str,
    user: dict[str, Any],
    session: McpSession,
):
    """按当前 MCP 会话装配工具运行时，来源固定标记为 mcp。"""
    settings = request.app.state.settings
    receipts = getattr(request.app.state, "receipt_store", None) or get_receipt_store()
    audits = getattr(request.app.state, "audit_store", None) or get_audit_store()
    return build_graph_runtime(
        settings,
        request.app.state.http,
        getattr(request.app.state, "pool", None),
        request.app.state.confirmations,
        authorization,
        user,
        deadline=time.monotonic() + settings.agent_timeout_seconds,
        thread_id=f"mcp:{session.id}",
        receipts=receipts,
        audits=audits,
        source="mcp",
        client=_client_label(session),
    )


def _text_content(text: str) -> list[dict[str, str]]:
    """把工具结果压缩为单个文本内容块，避免超出客户端消息长度。"""
    limit = 30000
    if len(text) > limit:
        text = text[:limit] + "\n…（内容过长已截断）"
    return [{"type": "text", "text": text}]


def _execution_result(execution: ToolExecution) -> dict[str, Any]:
    """把 ToolExecution 转换为 MCP content/isError/structuredContent 结构。"""
    payload = execution.result or {}
    ok = bool(payload.get("ok"))
    error = payload.get("error") or {}
    data = payload.get("data")
    structured: dict[str, Any] = {
        "tool": execution.tool_name,
        "status": execution.status,
        "ok": ok,
    }
    if execution.confirmation:
        structured["confirmation"] = execution.confirmation
    if data is not None:
        structured["data"] = data
    if error:
        structured["error"] = error
    if execution.confirmation:
        lead = (
            "工具尚未执行，已生成待确认草案。请核对 draft 后，把 confirmation.token "
            "放入 arguments.confirmation_token 再次调用同一工具。\n"
        )
    elif ok:
        lead = "工具执行成功。\n"
    else:
        lead = f"工具执行失败：{error.get('message') or '未知错误'}\n"
    text = lead + json.dumps(structured, ensure_ascii=False, indent=2)
    return {
        "content": _text_content(text),
        "isError": not ok,
        "structuredContent": structured,
    }


def _payload_result(payload: dict[str, Any], tool_name: str) -> dict[str, Any]:
    """把确认写入的 ok/data/error 结果转换为 MCP 工具结果。"""
    ok = bool(payload.get("ok"))
    error = payload.get("error") or {}
    structured: dict[str, Any] = {
        "tool": tool_name,
        "status": "confirmed" if ok else "failed",
        "ok": ok,
    }
    if payload.get("data") is not None:
        structured["data"] = payload.get("data")
    if error:
        structured["error"] = error
    lead = (
        "确认写入已执行成功。\n"
        if ok
        else f"确认写入执行失败：{error.get('message') or '未知错误'}\n"
    )
    return {
        "content": _text_content(lead + json.dumps(structured, ensure_ascii=False, indent=2)),
        "isError": not ok,
        "structuredContent": structured,
    }


def _required_permission(pending: Any) -> str:
    """确认写入前按工具与审批动作重新计算所需权限点。"""
    if getattr(pending, "tool_name", "") == "decide_purchase_request":
        action = str((getattr(pending, "payload", None) or {}).get("action") or "approve")
        return APPROVAL_APPROVE if action == "approve" else APPROVAL_REJECT
    return PURCHASE_REQUEST_CREATE


async def _mark_receipt_failed(
    request: Request,
    pending: Any,
    user: dict[str, Any],
    code: str,
    message: str,
) -> dict[str, Any] | None:
    """确认后权限或工具状态变化时，把回执收敛为失败而不是留下永久待确认。"""
    store = getattr(request.app.state, "receipt_store", None)
    if store is None:
        return None
    try:
        return await store.mark_decision(
            idempotency_key=getattr(pending, "idempotency_key", ""),
            status="failed",
            confirmed_by=str(user.get("id") or ""),
            confirmed_by_name=str(user.get("displayName") or user.get("name") or ""),
            confirmed_role=str(user.get("role") or ""),
            error={"code": code, "message": message},
        )
    except Exception:
        logger.warning("MCP 确认回执更新失败：%s", getattr(pending, "trace_id", ""), exc_info=True)
        return None


async def _audit_confirmation_denied(
    request: Request,
    session: McpSession,
    user: dict[str, Any],
    pending: Any | None,
    *,
    code: str,
    message: str,
    result_status: str,
    confirmation_status: str = "declined",
    receipt: dict[str, Any] | None = None,
    tool_name: str = "",
    run_id: str = "",
) -> None:
    """确认门禁拒绝同样写 source=mcp 审计，失败不影响 MCP 返回。"""
    await record_confirmation_audit(
        request,
        pending,
        user,
        action="confirm_write",
        allowed=False,
        result_status=result_status,
        confirmation_status=confirmation_status,
        deny_reason=code,
        error={"code": code, "message": message},
        receipt=receipt,
        tool_name=tool_name,
        source="mcp",
        client=_client_label(session),
        run_id=run_id,
    )


async def _handle_confirmed_write(
    request: Request,
    session: McpSession,
    user: dict[str, Any],
    authorization: str,
    tool_name: str,
    token: str,
    call_run_id: str,
) -> dict[str, Any]:
    """消费一次性 token 并复用网页确认写入链路，重复/过期/他人 token 均拒绝。"""
    confirmations = request.app.state.confirmations
    status, pending = await confirmations.inspect(token, authorization)
    if status == "forbidden":
        await _audit_confirmation_denied(
            request,
            session,
            user,
            pending,
            code="confirmation_forbidden",
            message="确认凭证与当前登录账号不匹配",
            result_status="forbidden",
            tool_name=tool_name,
            run_id=call_run_id,
        )
        return {
            "content": _text_content("确认凭证与当前登录账号不匹配，未执行写入。"),
            "isError": True,
            "structuredContent": {
                "tool": tool_name,
                "status": "failed",
                "error": {"code": "confirmation_forbidden"},
            },
        }
    if status == "expired" or pending is None:
        await _audit_confirmation_denied(
            request,
            session,
            user,
            pending,
            code="confirmation_expired",
            message="确认凭证不存在、已使用或已过期",
            result_status="expired",
            confirmation_status="expired",
            tool_name=tool_name,
            run_id=call_run_id,
        )
        return {
            "content": _text_content("确认凭证不存在、已使用或已过期，请重新生成草案。"),
            "isError": True,
            "structuredContent": {
                "tool": tool_name,
                "status": "failed",
                "error": {"code": "confirmation_expired"},
            },
        }
    if pending.tool_name != tool_name:
        message = (
            f"确认凭证属于工具『{pending.tool_name}』，不能用于『{tool_name}』，"
            "凭证未被消费。"
        )
        await _audit_confirmation_denied(
            request,
            session,
            user,
            pending,
            code="confirmation_forbidden",
            message=message,
            result_status="forbidden",
            tool_name=tool_name,
            run_id=call_run_id,
        )
        return {
            "content": _text_content(message),
            "isError": True,
            "structuredContent": {
                "tool": tool_name,
                "status": "failed",
                "error": {"code": "confirmation_forbidden", "message": message},
            },
        }

    # 只有归属、工具名和有效期都匹配后才原子消费，避免错误请求烧毁有效 token。
    status, pending = await confirmations.consume(token, authorization)
    if status != "ok" or pending is None:
        await _audit_confirmation_denied(
            request,
            session,
            user,
            pending,
            code="confirmation_expired",
            message="确认凭证已被其他请求消费或已过期",
            result_status="expired",
            confirmation_status="expired",
            tool_name=tool_name,
            run_id=call_run_id,
        )
        return {
            "content": _text_content("确认凭证已被其他请求消费或已过期。"),
            "isError": True,
            "structuredContent": {
                "tool": tool_name,
                "status": "failed",
                "error": {"code": "confirmation_expired"},
            },
        }

    required = _required_permission(pending)
    if required not in permissions_for_user(user):
        message = "当前账号无权执行该确认操作。"
        receipt = await _mark_receipt_failed(request, pending, user, "forbidden_tool", message)
        await record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=False,
            result_status="forbidden",
            confirmation_status="confirmed",
            deny_reason="forbidden_tool",
            error={"code": "forbidden_tool", "message": message},
            receipt=receipt,
            source="mcp",
            client=_client_label(session),
        )
        return _payload_result(
            {"ok": False, "data": None, "error": {"code": "forbidden_tool", "message": message}},
            tool_name,
        )
    if not get_tool_settings_store().is_enabled(pending.tool_name):
        message = "该工具已被管理员停用，请稍后再试。"
        receipt = await _mark_receipt_failed(request, pending, user, "tool_disabled", message)
        await record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=False,
            result_status="disabled",
            confirmation_status="confirmed",
            deny_reason="tool_disabled",
            error={"code": "tool_disabled", "message": message},
            receipt=receipt,
            source="mcp",
            client=_client_label(session),
        )
        return _payload_result(
            {"ok": False, "data": None, "error": {"code": "tool_disabled", "message": message}},
            tool_name,
        )

    business = BusinessAPI(request.app.state.http, request.app.state.settings.api_base_url)
    payload = await execute_confirmed_write(
        request,
        pending,
        authorization,
        business,
        user,
        source="mcp",
        client=_client_label(session),
    )
    return _payload_result(payload, tool_name)


async def _dispatch(
    request: Request,
    session: McpSession,
    user: dict[str, Any],
    authorization: str,
    method: str,
    params: dict[str, Any],
    request_id: Any,
) -> dict[str, Any]:
    """执行 MCP 请求方法；只实现工具平台所需的核心方法。"""
    settings = request.app.state.settings
    if method == "ping":
        return result_payload(request_id, {})
    if method == "tools/list":
        registry = build_registry(
            HANDLERS,
            settings.tool_timeout_seconds,
            disabled=get_tool_settings_store().disabled(),
        )
        permissions = permissions_for_user(user)
        tools = [
            tool_descriptor(spec)
            for spec in registry.values()
            if spec.enabled
            and spec.allowed(permissions, authenticated=bool(user))
        ]
        return result_payload(request_id, {"tools": tools})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not name:
            raise JsonRpcError(INVALID_PARAMS, "tools/call 缺少工具名称 name。")
        if not isinstance(arguments, dict):
            raise JsonRpcError(INVALID_PARAMS, "tools/call 的 arguments 必须是 JSON 对象。")
        registry = build_registry(
            HANDLERS,
            settings.tool_timeout_seconds,
            disabled=get_tool_settings_store().disabled(),
        )
        spec = registry.get(name)
        if spec is None:
            raise JsonRpcError(INVALID_PARAMS, f"未知工具：{name}")
        token = arguments.pop("confirmation_token", None)
        if token is not None and (not isinstance(token, str) or not token.strip()):
            raise JsonRpcError(INVALID_PARAMS, "confirmation_token 必须是非空字符串。")
        if token and spec.confirm_required:
            call_run_id = str(uuid4())
            result = await _handle_confirmed_write(
                request,
                session,
                user,
                authorization,
                name,
                token.strip(),
                call_run_id,
            )
            return result_payload(request_id, result)
        runtime = _build_runtime(request, authorization, user, session)
        call_run_id = str(uuid4())
        execution = await runtime.tool_runtime.execute(
            name,
            arguments,
            runtime.tool_context,
            call_run_id,
        )
        return result_payload(request_id, _execution_result(execution))
    raise JsonRpcError(METHOD_NOT_FOUND, f"MCP 不支持方法：{method}")


@router.post("", include_in_schema=False)
async def mcp_post(request: Request) -> Response:
    """处理单条 JSON-RPC 消息；通知返回 202，请求返回 JSON-RPC 结果。"""
    settings = request.app.state.settings
    if not settings.mcp_enabled:
        return _error_response(
            None,
            MCP_DISABLED,
            "MCP 服务未启用，请设置 AI_MCP_ENABLED=true 后重启 AI 服务。",
            http_status=404,
        )
    origin_error = _check_origin(request)
    if origin_error:
        return _error_response(
            None,
            origin_error.code,
            origin_error.message,
            http_status=origin_error.http_status,
        )

    raw = await request.body()
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, ValueError):
        return _error_response(None, PARSE_ERROR, "请求体不是合法 JSON。", http_status=400)
    if not isinstance(payload, dict):
        return _error_response(
            None,
            INVALID_REQUEST,
            "Streamable HTTP 只接受单个 JSON-RPC 对象，不支持批量或空请求。",
            http_status=400,
        )
    request_id = payload.get("id")
    authorization = request.headers.get("authorization", "")
    user, auth_error = await _authenticate(request, request_id, authorization)
    if auth_error:
        return auth_error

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
    is_notification = "id" not in payload

    if method == "initialize":
        if is_notification:
            return _error_response(
                None,
                INVALID_REQUEST,
                "initialize 必须是带 id 的 JSON-RPC 请求。",
                http_status=400,
            )
        client_info = params.get("clientInfo") or {}
        if not isinstance(client_info, dict):
            client_info = {}
        requested = str(params.get("protocolVersion") or "")
        negotiated = (
            requested if requested in SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        )
        session = await _sessions(request).create(
            user_id=str(user.get("id") or ""),
            authorization=authorization,
            client_name=str(
                client_info.get("name")
                or request.headers.get("user-agent")
                or "unknown-client"
            ),
            client_version=str(client_info.get("version") or ""),
            protocol_version=negotiated,
        )
        result = {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "procure-sync-ai", "version": settings.version},
            "instructions": (
                "采购协同 AI 工具平台。所有业务数据按当前 Authorization 的"
                "角色与部门范围返回；写工具首次调用只生成待确认草案，"
                "确认后携带 confirmation_token 再次调用才会执行。"
            ),
        }
        return JSONResponse(result_payload(request_id, result), headers=_session_headers(session))

    session, session_error = await _require_session(
        request, request_id, user, authorization
    )
    if session_error:
        return session_error
    assert session is not None
    protocol_header = request.headers.get("mcp-protocol-version", "")
    if protocol_header and protocol_header not in SUPPORTED_PROTOCOL_VERSIONS:
        return _error_response(
            request_id,
            INVALID_REQUEST,
            f"不支持的 MCP-Protocol-Version：{protocol_header}",
            http_status=400,
            headers=_session_headers(session),
        )

    if is_notification:
        # 通知不需要 JSON-RPC 响应；未知通知同样静默接受，避免客户端反复重试。
        return Response(status_code=202, headers=_session_headers(session))

    try:
        body = await _dispatch(
            request, session, user, authorization, method, params, request_id
        )
    except JsonRpcError as error:
        return _error_response(
            request_id,
            error.code,
            error.message,
            http_status=error.http_status,
            data=error.data,
            headers=_session_headers(session),
        )
    except Exception:
        logger.exception("MCP 请求执行失败：method=%s session=%s", method, session.id)
        return _error_response(
            request_id,
            INTERNAL_ERROR,
            "MCP 请求执行失败，请稍后重试。",
            http_status=500,
            headers=_session_headers(session),
        )
    return JSONResponse(body, headers=_session_headers(session))


@router.get("", include_in_schema=False)
async def mcp_get() -> Response:
    """当前不提供服务端主动 SSE 流，按规范返回 405 并提示可用方法。"""
    return Response(
        status_code=405,
        headers={"Allow": "POST, DELETE", "Cache-Control": "no-store"},
    )


@router.delete("", include_in_schema=False)
async def mcp_delete(request: Request) -> Response:
    """客户端主动结束会话，返回 204；鉴权与归属校验和 POST 保持一致。"""
    settings = request.app.state.settings
    if not settings.mcp_enabled:
        return _error_response(
            None,
            MCP_DISABLED,
            "MCP 服务未启用。",
            http_status=404,
        )
    origin_error = _check_origin(request)
    if origin_error:
        return _error_response(
            None,
            origin_error.code,
            origin_error.message,
            http_status=origin_error.http_status,
        )
    authorization = request.headers.get("authorization", "")
    user, auth_error = await _authenticate(request, None, authorization)
    if auth_error:
        return auth_error
    session, session_error = await _require_session(request, None, user or {}, authorization)
    if session_error:
        return session_error
    assert session is not None
    deleted = await _sessions(request).delete(session.id)
    if not deleted:
        return _error_response(
            None,
            SESSION_REQUIRED,
            "MCP 会话不存在或已过期。",
            http_status=404,
        )
    return Response(status_code=204)
