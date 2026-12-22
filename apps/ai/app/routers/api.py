"""AI 接口：知识库检索、Agent 工具对话、写操作确认与调用日志。"""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.memory import MemorySaver
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from app.agent.graph import build_agent_graph, graph_config, resume_graph
from app.agent.runtime import build_graph_runtime
from app.prompts import SYSTEM_PROMPT_SPEC, TOOL_PROMPT_SPEC
from app.schemas.api import (
    ApprovalNotificationRequest,
    CancelRequest,
    ChatRequest,
    ConfirmRequest,
    ConversationDetail,
    ConversationListResponse,
    DocumentResponse,
    HealthResponse,
    PreferenceUpdate,
    SearchRequest,
    SearchResponse,
    SupplierDraftCancelRequest,
    SupplierDraftConfirmRequest,
    SupplierDraftUpsertRequest,
    WriteDraftActionRequest,
    WriteDraftActiveActionRequest,
    WriteDraftUpsertRequest,
)
from app.services.agent import stream_agent
from app.services.business_api import BusinessAPI, BusinessError
from app.services.conversations import ConversationStore
from app.services.documents import extract_text, save_document, search_documents, split_text
from app.services.embedding import create_embedding
from app.services.history import build_history_plan, plan_history
from app.services.n8n_agent import stream_n8n_agent
from app.services.notifications import filter_unnotified, record_notified
from app.services.preferences import PreferenceStore
from app.services.rag import retrieve_sources
from app.services.tasks import (
    attach_result,
    close_thread_task,
    finish_task,
    recent_tasks,
    start_task,
)
from app.services.traces import recent_traces, record_trace
from app.services.write_drafts import (
    SupplierDraftStore,
    WriteDraftStore,
    confirmation_is_explicit,
)
from app.services.write_operations import get_operation
from app.tools.handlers import failure
from app.tools.permissions import (
    PURCHASE_REQUEST_CREATE,
    permissions_for_user,
)

logger = logging.getLogger(__name__)

# 所有 AI 接口统一位于独立前缀，便于网关单独路由。
router = APIRouter(prefix="/api/ai")

# 前端会话标识只允许 URL 安全字符，避免把任意字符串写进检查点命名空间。
THREAD_CLIENT_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _scoped_thread_id(user: dict[str, Any] | None, client_thread_id: str | None) -> tuple[str, str]:
    """返回对前端展示的会话标识和按用户隔离的检查点 thread_id。"""
    client = client_thread_id if client_thread_id else uuid4().hex
    if not THREAD_CLIENT_PATTERN.fullmatch(client):
        client = uuid4().hex
    user_id = str((user or {}).get("id") or "")
    # 匿名会话每次请求独立命名，避免不同访客复用同一个检查点命名空间。
    owner = f"user:{user_id}" if user_id else f"anon:{uuid4().hex}"
    return client, f"{owner}:{client}"


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> dict:
    """依赖不可用时仍返回 200，让调用方区分存活和就绪状态。"""
    settings = request.app.state.settings
    db_ok = False
    checkpoint_ok = False
    try:
        async with request.app.state.pool.connection() as connection:
            await connection.execute("SELECT 1 FROM ai.documents LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.chunks LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.sessions LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.messages LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tool_traces LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.confirmations LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.write_drafts LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tasks LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.user_preferences LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.approval_notifications LIMIT 0")
            cursor = await connection.execute("""
                SELECT format_type(atttypid, atttypmod) AS type FROM pg_attribute
                WHERE attrelid = 'ai.chunks'::regclass AND attname = 'embedding'
            """)
            row = await cursor.fetchone()
            db_ok = row is not None and row["type"] == f"vector({settings.embedding_dim})"
            await connection.execute("SELECT 1 FROM ai.checkpoints LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.checkpoint_migrations LIMIT 0")
            checkpoint_ok = True
    except (DatabaseError, PoolTimeout):
        pass
    return {
        "status": "ok" if db_ok and checkpoint_ok else "degraded",
        "db_ok": db_ok,
        "checkpoint_ok": checkpoint_ok,
        "llm_configured": settings.llm_configured,
        "version": settings.version,
    }


def sse_event(name: str, payload: dict) -> str:
    """把具名事件编码为 SSE 帧，前端按 event 字段分流。"""
    return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def sse_error(code: str, message: str) -> str:
    """错误使用具名事件，前端无需解析堆栈。"""
    return sse_event("error", {"code": code, "message": message})


def _verify_n8n_bridge(request: Request) -> None:
    """只允许持有共享桥接密钥的 n8n 工具修改写操作草稿。"""
    expected = request.app.state.settings.n8n_bridge_token.get_secret_value()
    provided = request.headers.get("x-bridge-token", "")
    if not expected or not provided or not secrets.compare_digest(expected, provided):
        raise HTTPException(401, "n8n 桥接鉴权失败")


@router.post("/notifications/approvals/filter")
async def filter_approval_notifications(
    request: Request, body: ApprovalNotificationRequest
) -> dict:
    """n8n 发送前查询尚未通知的申请单，返回顺序与提交顺序一致。"""
    _verify_n8n_bridge(request)
    new_ids = await filter_unnotified(request.app.state.pool, body.ids)
    return {"new_ids": new_ids}


@router.post("/notifications/approvals/record")
async def record_approval_notifications(
    request: Request, body: ApprovalNotificationRequest
) -> dict:
    """通知发送成功后登记单号；登记失败时下一轮仍会重试，不会静默丢失。"""
    _verify_n8n_bridge(request)
    recorded = await record_notified(request.app.state.pool, body.ids, body.request_nos)
    return {"recorded": recorded}


async def _login_user(request: Request, authorization: str) -> dict[str, Any]:
    """复用当前用户 Bearer 会话解析身份，不接受模型自行伪造用户 ID。"""
    if not authorization:
        raise HTTPException(401, "缺少登录凭证")
    business = BusinessAPI(request.app.state.http, request.app.state.settings.api_base_url)
    try:
        return await business.session(authorization)
    except BusinessError as error:
        raise HTTPException(error.status_code or 502, error.message) from error


async def _write_draft_user(request: Request, authorization: str) -> dict[str, Any]:
    """保留写草稿调用名，统一复用登录会话校验。"""
    return await _login_user(request, authorization)


def _write_spec(operation: str):
    """从白名单读取操作规范，拒绝模型携带任意接口。"""
    try:
        return get_operation(operation)
    except KeyError as error:
        raise HTTPException(422, f"不支持的写操作：{operation}") from error


def _check_write_permission(user: dict[str, Any], operation: str) -> None:
    """在进入草稿或业务写入前校验当前账号权限。"""
    spec = _write_spec(operation)
    if spec.permission not in permissions_for_user(user):
        raise HTTPException(403, f"当前账号无权执行{spec.label}")


async def _upsert_draft(
    request: Request,
    operation: str,
    session_id: str,
    requested_count: int,
    items: list[dict[str, Any]],
) -> dict:
    """通用保存草稿入口，只保存状态，不触碰业务表。"""
    _verify_n8n_bridge(request)
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    _check_write_permission(user, operation)
    try:
        data = await WriteDraftStore(
            request.app.state.pool,
            request.app.state.settings.write_draft_ttl_seconds,
        ).upsert(
            session_id,
            str(user.get("id") or ""),
            operation,
            requested_count,
            items,
        )
        return {"ok": True, "data": data, "error": None}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error


async def _confirm_draft(
    request: Request,
    operation: str,
    session_id: str,
    confirmation_text: str,
) -> dict:
    """通用确认入口，确认语句和当前用户权限均由服务端复核。"""
    _verify_n8n_bridge(request)
    if not confirmation_is_explicit(confirmation_text):
        return failure(
            "confirmation_required",
            "请明确回复“确认创建”或“可以创建”后，再执行写入。",
        )
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    _check_write_permission(user, operation)
    business = BusinessAPI(request.app.state.http, request.app.state.settings.api_base_url)
    try:
        return await WriteDraftStore(
            request.app.state.pool,
            request.app.state.settings.write_draft_ttl_seconds,
        ).confirm(
            session_id,
            str(user.get("id") or ""),
            operation,
            authorization,
            business,
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error


async def _cancel_draft(
    request: Request,
    operation: str,
    session_id: str,
) -> dict:
    """通用取消入口，只结束草稿，不触碰业务表。"""
    _verify_n8n_bridge(request)
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    _check_write_permission(user, operation)
    try:
        return await WriteDraftStore(
            request.app.state.pool,
            request.app.state.settings.write_draft_ttl_seconds,
        ).cancel(
            session_id,
            str(user.get("id") or ""),
            operation,
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error


async def _active_draft_operation(
    request: Request,
    session_id: str,
    user: dict[str, Any],
) -> str | None:
    """按当前用户可执行权限解析最新草稿，避免模型自行指定操作类型。"""
    data = await WriteDraftStore(
        request.app.state.pool,
        request.app.state.settings.write_draft_ttl_seconds,
    ).current_active(
        session_id,
        str(user.get("id") or ""),
        permissions_for_user(user),
    )
    return str(data["operation"]) if data else None


@router.get("/write-drafts/operations/current")
async def current_write_draft(
    request: Request,
    operation: str = Query(min_length=1, max_length=64),
    session_id: str = Query(min_length=1, max_length=160),
) -> dict:
    """供 n8n 在分类前读取指定业务对象的活动草稿。"""
    _verify_n8n_bridge(request)
    spec = _write_spec(operation)
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    _check_write_permission(user, spec.key)
    try:
        data = await WriteDraftStore(
            request.app.state.pool,
            request.app.state.settings.write_draft_ttl_seconds,
        ).current(
            session_id,
            str(user.get("id") or ""),
            operation,
        )
        return {"ok": True, "data": data, "error": None}
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error


@router.get("/write-drafts/operations/current-active")
async def current_active_write_draft(
    request: Request,
    session_id: str = Query(min_length=1, max_length=160),
) -> dict:
    """返回当前会话任意类型的活动草稿，供 n8n 直接进入写操作 Agent。"""
    _verify_n8n_bridge(request)
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    try:
        data = await WriteDraftStore(
            request.app.state.pool,
            request.app.state.settings.write_draft_ttl_seconds,
        ).current_active(
            session_id,
            str(user.get("id") or ""),
            permissions_for_user(user),
        )
        return {"ok": True, "data": data, "error": None}
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error


@router.post("/write-drafts/operations/active/confirm")
async def confirm_active_write_draft(
    body: WriteDraftActiveActionRequest,
    request: Request,
) -> dict:
    """确认当前最新活动草稿，operation 由服务端解析而不是由模型填写。"""
    _verify_n8n_bridge(request)
    if not body.confirmation_text:
        return failure("confirmation_required", "确认时缺少用户原始消息。")
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    try:
        operation = await _active_draft_operation(request, body.session_id, user)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error
    if not operation:
        return failure("draft_not_ready", "当前没有可确认的写操作草案。")
    return await _confirm_draft(
        request,
        operation,
        body.session_id,
        body.confirmation_text,
    )


@router.post("/write-drafts/operations/active/cancel")
async def cancel_active_write_draft(
    body: WriteDraftActiveActionRequest,
    request: Request,
) -> dict:
    """取消当前最新活动草稿，operation 由服务端解析。"""
    _verify_n8n_bridge(request)
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    try:
        operation = await _active_draft_operation(request, body.session_id, user)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error
    if not operation:
        return failure("draft_not_ready", "当前没有可取消的写操作草案。")
    return await _cancel_draft(request, operation, body.session_id)


@router.post("/write-drafts/operations/{operation}/merge")
async def upsert_write_draft(
    operation: str,
    body: WriteDraftUpsertRequest,
    request: Request,
) -> dict:
    """通用保存写操作草稿；items 内的字段只由操作规范白名单处理。"""
    if body.operation != operation:
        raise HTTPException(422, "路径 operation 与请求体不一致")
    return await _upsert_draft(
        request,
        operation,
        body.session_id,
        body.requested_count,
        body.items,
    )


@router.post("/write-drafts/operations/{operation}/confirm")
async def confirm_write_draft(
    operation: str,
    body: WriteDraftActionRequest,
    request: Request,
) -> dict:
    """通用确认写操作草稿。"""
    if body.operation != operation:
        raise HTTPException(422, "路径 operation 与请求体不一致")
    if not body.confirmation_text:
        return failure("confirmation_required", "确认时缺少用户原始消息。")
    return await _confirm_draft(
        request,
        operation,
        body.session_id,
        body.confirmation_text,
    )


@router.post("/write-drafts/operations/{operation}/cancel")
async def cancel_write_draft(
    operation: str,
    body: WriteDraftActionRequest,
    request: Request,
) -> dict:
    """通用取消写操作草稿。"""
    if body.operation != operation:
        raise HTTPException(422, "路径 operation 与请求体不一致")
    return await _cancel_draft(request, operation, body.session_id)


@router.post("/write-drafts/suppliers")
async def upsert_supplier_draft(
    body: SupplierDraftUpsertRequest,
    request: Request,
) -> dict:
    """接收模型提取的稀疏字段并合并到当前会话草稿，不执行任何业务写入。"""
    return await _upsert_draft(
        request,
        "supplier_batch_create",
        body.session_id,
        body.requested_count,
        [item.model_dump() for item in body.suppliers],
    )


@router.get("/write-drafts/suppliers/current")
async def current_supplier_draft(
    request: Request,
    session_id: str = Query(min_length=1, max_length=160),
) -> dict:
    """供 n8n 在分类前读取活动草稿，已有上下文时直接进入写操作 Agent。"""
    _verify_n8n_bridge(request)
    authorization = request.headers.get("authorization", "")
    user = await _write_draft_user(request, authorization)
    _check_write_permission(user, "supplier_batch_create")
    try:
        data = await SupplierDraftStore(
            request.app.state.pool,
            request.app.state.settings.write_draft_ttl_seconds,
        ).current(session_id, str(user.get("id") or ""))
        return {"ok": True, "data": data, "error": None}
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 写操作草稿数据库不可用") from error


@router.post("/write-drafts/suppliers/confirm")
async def confirm_supplier_draft(
    body: SupplierDraftConfirmRequest,
    request: Request,
) -> dict:
    """仅在当前用户原话明确确认时，调用 NestJS 事务接口批量创建供应商。"""
    return await _confirm_draft(
        request,
        "supplier_batch_create",
        body.session_id,
        body.confirmation_text,
    )


@router.post("/write-drafts/suppliers/cancel")
async def cancel_supplier_draft(
    body: SupplierDraftCancelRequest,
    request: Request,
) -> dict:
    """用户明确取消时只结束草稿，不触碰采购业务表。"""
    return await _cancel_draft(
        request,
        "supplier_batch_create",
        body.session_id,
    )


@router.get("/conversations", response_model=ConversationListResponse)
async def list_conversations(
    request: Request,
    limit: int = Query(default=30, ge=1, le=50),
) -> dict:
    """只返回当前登录账号的会话摘要，匿名访问不能读取任何历史。"""
    authorization = request.headers.get("authorization", "")
    user = await _login_user(request, authorization)
    user_id = str(user.get("id") or "")
    try:
        items = await request.app.state.conversations.list_for_user(user_id, limit)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 会话数据库暂不可用") from error
    return {"items": items}


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(conversation_id: UUID, request: Request) -> dict:
    """加载当前账号拥有的会话消息；其他账号的 UUID 统一返回不存在。"""
    authorization = request.headers.get("authorization", "")
    user = await _login_user(request, authorization)
    try:
        conversation = await request.app.state.conversations.get_for_user(
            str(user.get("id") or ""),
            str(conversation_id),
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 会话数据库暂不可用") from error
    if conversation is None:
        raise HTTPException(404, "会话不存在")
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: UUID, request: Request) -> None:
    """删除当前账号的会话，消息由数据库外键级联删除。"""
    authorization = request.headers.get("authorization", "")
    user = await _login_user(request, authorization)
    try:
        deleted = await request.app.state.conversations.delete_for_user(
            str(user.get("id") or ""),
            str(conversation_id),
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 会话数据库暂不可用") from error
    if not deleted:
        raise HTTPException(404, "会话不存在")


@router.get("/preferences")
async def get_preferences(request: Request) -> dict:
    """返回当前账号的显式回答偏好，不暴露其他用户的设置。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        data = await PreferenceStore(request.app.state.pool).get(
            str(user.get("id") or "")
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 偏好数据库暂不可用") from error
    return {"items": data}


@router.put("/preferences")
async def put_preferences(body: PreferenceUpdate, request: Request) -> dict:
    """只允许修改白名单偏好；空字符串会删除对应设置。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    values = {
        key: value
        for key, value in body.model_dump(exclude_unset=True).items()
        if value is not None
    }
    try:
        data = await PreferenceStore(request.app.state.pool).put(
            str(user.get("id") or ""),
            values,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 偏好数据库暂不可用") from error
    return {"items": data}


@router.post("/chat")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    """先检索知识库，再交给 Agent 循环调用工具并流式返回。"""
    settings = request.app.state.settings
    authorization = request.headers.get("authorization", "")

    async def stream() -> AsyncIterator[str]:
        """错误保持 SSE 协议可读，绝不把上游鉴权响应或密钥直接返回。"""
        deadline = time.monotonic() + settings.agent_timeout_seconds
        timeout_message = (
            f"本轮处理已达到 {settings.agent_timeout_seconds:g} 秒上限，"
            "请补充信息后重试。"
        )
        latest_user_text = next(
            (message.content for message in reversed(body.messages) if message.role == "user"),
            "",
        )
        # 本轮任务号先于对话生成，消息、工具回执与最终单据都挂在同一个工单下。
        task_id = str(uuid4())
        # 会话校验有独立的短超时，失败时降级为通用问答而不是拖垮整轮对话。
        user: dict | None = None
        if authorization:
            try:
                async with asyncio.timeout(
                    min(3.0, max(0.001, deadline - time.monotonic()))
                ):
                    user = await BusinessAPI(
                        request.app.state.http, settings.api_base_url
                    ).session(authorization)
            except TimeoutError:
                yield sse_event(
                    "warning", {"message": "登录状态校验超时，本轮未开放业务工具。"}
                )
            except BusinessError as error:
                message = (
                    "登录状态已失效，本轮仅提供通用问答。"
                    if error.code == "unauthorized"
                    else "登录状态校验失败，本轮未开放业务工具。"
                )
                yield sse_event("warning", {"message": message})
            except httpx.HTTPError:
                yield sse_event(
                    "warning", {"message": "业务服务不可用，本轮未开放业务工具。"}
                )

        conversation_id: str | None = None
        user_id = str((user or {}).get("id") or "")
        # 显式偏好只影响回答风格；读取失败不阻断对话，也不把偏好当作业务事实。
        preferences: dict[str, Any] = {}
        if user_id and getattr(request.app.state, "pool", None):
            try:
                preferences = await PreferenceStore(request.app.state.pool).get(user_id)
            except (DatabaseError, PoolTimeout):
                logger.warning("AI 偏好读取失败：user_id=%s", user_id, exc_info=True)
        conversation_store: ConversationStore | None = getattr(
            request.app.state, "conversations", None
        )
        persistence_ready = bool(
            user_id
            and conversation_store
            and getattr(request.app.state, "pool", None)
        )
        if persistence_ready and latest_user_text:
            try:
                conversation = await conversation_store.ensure(
                    user_id,
                    body.thread_id,
                    latest_user_text,
                )
                conversation_id = str(conversation["id"])
                await conversation_store.append_message(
                    user_id,
                    conversation_id,
                    "user",
                    latest_user_text,
                    {"kind": "chat", "task_id": task_id},
                )
            except (DatabaseError, PoolTimeout):
                yield sse_event("warning", {"message": "会话记录暂不可用，本轮仍可继续问答。"})
                conversation_id = None
            except Exception:
                logger.exception("创建或保存 AI 会话失败")
                conversation_id = None

        client_thread_id, thread_id = _scoped_thread_id(
            user, conversation_id or body.thread_id
        )
        # 任务记录允许在没有会话历史时独立存在，只要有数据库与登录用户。
        if user_id and getattr(request.app.state, "pool", None):
            await start_task(
                request.app.state.pool,
                task_id,
                thread_id,
                user_id,
                latest_user_text,
                f"{SYSTEM_PROMPT_SPEC.label},{TOOL_PROMPT_SPEC.label}",
            )
        assistant_text = ""
        collected_sources: list[dict[str, Any]] = []
        collected_warning = ""
        confirmation_expired = False
        pending_confirmation = False
        assistant_persisted = False
        stop_reason = ""

        async def persist_assistant() -> None:
            """在发送 DONE 前保存本轮回复，客户端主动断开时也会尽力落库。"""
            nonlocal assistant_persisted
            if assistant_persisted or not persistence_ready or not conversation_id or not user_id:
                return
            assistant_persisted = True
            content = assistant_text.strip()[:30000]
            kind = "chat"
            if not content and confirmation_expired:
                # 一次性确认令牌不进入历史，只保留可理解的失效说明。
                content = "本轮生成了待确认写操作，确认凭证不会写入历史，请重新发起。"
                kind = "confirmation_expired"
            if not content and not collected_sources and not collected_warning:
                return
            try:
                await conversation_store.append_message(
                    user_id,
                    conversation_id,
                    "assistant",
                    content,
                    {
                        "kind": kind,
                        "sources": collected_sources,
                        "warning": collected_warning,
                        "task_id": task_id,
                    },
                )
            except (DatabaseError, PoolTimeout):
                logger.warning("保存 AI 助手消息失败", exc_info=True)
            except Exception:
                logger.exception("保存 AI 助手消息出现未预期异常")

        # 前端保存该值并在后续轮次回传，确认恢复才能找到同一个检查点线程。
        try:
            yield sse_event("thread", {"thread_id": client_thread_id})
            # 先返回线程标识，再做历史压缩；摘要有独立超时，不会拖住整轮。
            try:
                history_plan = await build_history_plan(
                    body.messages,
                    settings,
                    request.app.state.http,
                    conversation_store if persistence_ready else None,
                    user_id,
                    conversation_id,
                    deadline,
                    # n8n 工作流自带记忆窗口，这里只裁剪消息，不额外消耗一次模型调用。
                    summarize=settings.agent_backend != "n8n",
                )
            except Exception:
                # 摘要属于增强能力，任何异常都应退回纯窗口，不能中断本轮对话。
                logger.warning("历史窗口压缩失败，本轮仅裁剪消息", exc_info=True)
                history_plan = plan_history(
                    body.messages,
                    settings.chat_max_messages,
                    settings.chat_max_chars,
                )
            if settings.agent_backend == "n8n":
                if user is None or not authorization:
                    yield sse_error("unauthorized", "登录状态已失效，请重新登录后使用 n8n 助手。")
                    await persist_assistant()
                    yield "data: [DONE]\n\n"
                    return
                try:
                    async with asyncio.timeout(max(0.001, deadline - time.monotonic())):
                        async for name, payload in stream_n8n_agent(
                            settings,
                            request.app.state.http,
                            history_plan.messages,
                            authorization,
                            user,
                            thread_id,
                            use_knowledge_base=body.use_knowledge_base,
                        ):
                            if await request.is_disconnected():
                                return
                            if name == "token":
                                assistant_text += str(payload.get("content") or "")
                            elif name == "sources":
                                raw_sources = payload.get("sources")
                                if isinstance(raw_sources, list):
                                    collected_sources = raw_sources
                            elif name == "warning":
                                collected_warning = str(payload.get("message") or "")
                            elif name == "tool_result" and payload.get("confirmation"):
                                confirmation_expired = True
                                pending_confirmation = True
                            yield sse_event(name, payload)
                except TimeoutError:
                    assistant_text += timeout_message
                    yield sse_event("token", {"content": timeout_message})
                    stop_reason = "timeout"
                except Exception:
                    logger.exception("n8n 工作流桥接失败：thread_id=%s", thread_id)
                    yield sse_error("n8n_failed", "n8n 工作流处理失败，请稍后重试。")
                    stop_reason = "n8n_failed"
                await persist_assistant()
                yield "data: [DONE]\n\n"
                return

            query = latest_user_text
            hits: list[dict] = []
            if body.use_knowledge_base and query:
                try:
                    provider = create_embedding(settings, request.app.state.http)
                    hits, sources = await asyncio.wait_for(
                        retrieve_sources(
                            request.app.state.pool,
                            provider,
                            query,
                            settings.kb_top_k,
                            settings.kb_min_similarity,
                            settings=settings,
                            http=request.app.state.http,
                            history=body.messages,
                        ),
                        timeout=max(0.001, deadline - time.monotonic()),
                    )
                    if sources:
                        collected_sources = sources
                        yield sse_event("sources", {"sources": sources})
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    httpx.HTTPError,
                    DatabaseError,
                    PoolTimeout,
                ):
                    collected_warning = "知识库检索失败，本轮仅使用通用对话。"
                    yield sse_event("warning", {"message": collected_warning})
                except TimeoutError:
                    assistant_text += timeout_message
                    yield sse_event("token", {"content": timeout_message})
                    await persist_assistant()
                    yield "data: [DONE]\n\n"
                    return
            try:
                async with asyncio.timeout(max(0.001, deadline - time.monotonic())):
                    async for name, payload in stream_agent(
                        settings,
                        request.app.state.http,
                        request.app.state.pool,
                        request.app.state.confirmations,
                        history_plan.messages,
                        hits,
                        authorization,
                        deadline=deadline,
                        user=user,
                        thread_id=thread_id,
                        checkpointer=request.app.state.checkpointer,
                        preferences=preferences,
                        history_summary=history_plan.summary,
                    ):
                        if await request.is_disconnected():
                            return
                        if name == "token":
                            assistant_text += str(payload.get("content") or "")
                        elif name == "sources":
                            raw_sources = payload.get("sources")
                            if isinstance(raw_sources, list):
                                collected_sources = raw_sources
                        elif name == "warning":
                            collected_warning = str(payload.get("message") or "")
                        elif name == "tool_result" and payload.get("confirmation"):
                            confirmation_expired = True
                            pending_confirmation = True
                        elif name == "done":
                            # 停止原因由图节点回传，任务记录与前端据此解释本轮结果。
                            stop_reason = str(payload.get("stop_reason") or "completed")
                        yield sse_event(name, payload)
            except TimeoutError:
                assistant_text += timeout_message
                yield sse_event("token", {"content": timeout_message})
                stop_reason = "timeout"
            except Exception:
                # 未预期异常只返回稳定错误码，详细堆栈留在服务端日志。
                yield sse_error("agent_failed", "AI 助手处理失败，请稍后重试。")
                stop_reason = "agent_failed"
            await persist_assistant()
            yield "data: [DONE]\n\n"
        finally:
            # 客户端提前断开时会跳过 DONE，仍在生成器关闭前尽力保存已生成内容。
            await persist_assistant()
            if user_id and getattr(request.app.state, "pool", None):
                # 任务收尾放在 finally，正常结束、超时与客户端断开都会记录终态。
                await finish_task(
                    request.app.state.pool,
                    task_id,
                    stop_reason or "completed",
                    # 等待人工确认时任务不结束，确认或取消后再落最终状态。
                    "waiting_confirmation" if pending_confirmation and not stop_reason else "",
                )

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _legacy_confirm(
    request: Request,
    pending: Any,
    authorization: str,
    business: BusinessAPI,
) -> dict:
    """未带检查点的旧凭证仍按原逻辑直接创建，保持接口向后兼容。"""
    started = time.perf_counter()
    # 旧凭证同样带上幂等键，升级后重试不会重复建单。
    payload = dict(pending.payload)
    if getattr(pending, "idempotency_key", ""):
        payload["idempotencyKey"] = pending.idempotency_key
    try:
        created = await business.post("/purchase-requests", authorization, payload)
    except BusinessError as error:
        unknown = error.code in {"timeout", "business_unavailable"} or (
            error.status_code or 0
        ) >= 500
        await record_trace(
            request.app.state.pool,
            trace_id=pending.trace_id,
            tool_name=pending.tool_name,
            arguments=pending.preview,
            status="confirm_unknown" if unknown else "confirm_failed",
            duration_ms=int((time.perf_counter() - started) * 1000),
            error={"code": error.code, "message": error.message},
        )
        if unknown:
            return failure(
                "write_unknown",
                "已提交创建请求但结果未知，请到采购申请列表核对，不要重复提交。",
            )
        return failure(error.code, error.message)
    except Exception:
        await record_trace(
            request.app.state.pool,
            trace_id=pending.trace_id,
            tool_name=pending.tool_name,
            arguments=pending.preview,
            status="confirm_unknown",
            duration_ms=int((time.perf_counter() - started) * 1000),
            error={"code": "write_unknown", "message": "确认创建结果未知"},
        )
        return failure(
            "write_unknown",
            "已提交创建请求但连接中断，结果未知，请到采购申请列表核对，不要重复提交。",
        )

    await record_trace(
        request.app.state.pool,
        trace_id=pending.trace_id,
        tool_name=pending.tool_name,
        arguments=pending.preview,
        status="confirmed",
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    return {"ok": True, "data": {"request": created}, "error": None}


async def _resume_pending(
    request: Request,
    pending: Any,
    authorization: str,
    user: dict | None,
    business: BusinessAPI,
    decision: str,
) -> dict | None:
    """恢复暂停的图，让 apply_confirmation 节点执行或取消写入。"""
    settings = request.app.state.settings
    runtime = build_graph_runtime(
        settings,
        request.app.state.http,
        request.app.state.pool,
        request.app.state.confirmations,
        authorization,
        user,
        business=business,
        deadline=time.monotonic() + settings.agent_timeout_seconds,
        thread_id=pending.thread_id,
        pending_write=pending,
    )
    graph = build_agent_graph(
        request.app.state.checkpointer or MemorySaver(),
        settings,
    )
    return await resume_graph(
        graph,
        graph_config(pending.thread_id, runtime),
        {"decision": decision},
        settings.agent_timeout_seconds,
    )


@router.post("/confirm")
async def confirm(body: ConfirmRequest, request: Request) -> dict:
    """用户确认后恢复 LangGraph，由确认节点真正调用业务接口创建申请。"""
    settings = request.app.state.settings
    if not body.confirmed:
        return failure("confirmation_required", "请先在确认卡片上确认创建。")
    authorization = request.headers.get("authorization", "")
    token_status, pending = await request.app.state.confirmations.consume(
        body.token, authorization
    )
    if token_status == "forbidden":
        return failure("confirmation_forbidden", "确认凭证与当前登录账号不匹配，请重新生成草案。")
    if token_status == "expired" or pending is None:
        return failure("confirmation_expired", "确认凭证不存在、已使用或已过期，请重新生成草案。")

    business = BusinessAPI(request.app.state.http, settings.api_base_url)
    # 确认前重新读取角色，防止草案签发后权限被撤销仍能写入。
    try:
        user = await business.session(authorization)
    except BusinessError as error:
        message = (
            "登录状态已失效，无法确认创建。"
            if error.code == "unauthorized"
            else "登录状态校验失败，请稍后重试。"
        )
        return failure("confirmation_forbidden", message)
    if PURCHASE_REQUEST_CREATE not in permissions_for_user(user):
        return failure("forbidden_tool", "当前账号无权创建采购申请。")

    # 旧版本签发的凭证没有 thread_id，继续走原来的直接创建路径。
    if not pending.thread_id:
        return await _legacy_confirm(request, pending, authorization, business)
    try:
        values = await _resume_pending(
            request, pending, authorization, user, business, "approved"
        )
    except TimeoutError:
        return failure(
            "write_unknown",
            "确认创建超时，结果未知。请到采购申请列表核对，不要重复提交。",
        )
    except Exception:
        logger.exception("LangGraph 确认恢复失败：trace_id=%s", pending.trace_id)
        return failure(
            "write_unknown",
            "确认创建结果未知，请到采购申请列表核对，不要重复提交。",
        )
    # 检查点不存在时仍按旧凭证创建，兼容升级前正在等待确认的会话。
    if values is None:
        return await _legacy_confirm(request, pending, authorization, business)
    status = values.get("confirmation_status")
    if status == "confirmed" and values.get("confirmation_result"):
        # 把真实单号回填到本轮任务，之后按工单号即可查到消息、回执与单据。
        await attach_result(
            request.app.state.pool,
            pending.thread_id,
            str(values["confirmation_result"].get("requestNo") or ""),
        )
        return {
            "ok": True,
            "data": {"request": values["confirmation_result"]},
            "error": None,
        }
    if status == "unknown":
        error = values.get("confirmation_error") or {}
        return failure(
            str(error.get("code") or "write_unknown"),
            str(error.get("message") or "确认创建结果未知，请到采购申请列表核对。"),
        )
    if status in {"failed", "expired"}:
        error = values.get("confirmation_error") or {}
        return failure(
            str(error.get("code") or "confirmation_expired"),
            str(error.get("message") or "确认创建失败，请重新生成草案。"),
        )
    return failure("confirmation_expired", "确认凭证不存在、已使用或已过期，请重新生成草案。")


@router.post("/cancel")
async def cancel(body: CancelRequest, request: Request) -> dict:
    """取消待确认写入：消费 token 并恢复暂停的图，不触碰业务表。"""
    authorization = request.headers.get("authorization", "")
    token_status, pending = await request.app.state.confirmations.consume(
        body.token, authorization
    )
    if token_status == "forbidden":
        return failure("confirmation_forbidden", "确认凭证与当前登录账号不匹配。")
    if token_status == "expired" or pending is None:
        return failure("confirmation_expired", "确认凭证不存在、已使用或已过期。")
    if pending.thread_id:
        business = BusinessAPI(
            request.app.state.http, request.app.state.settings.api_base_url
        )
        try:
            await _resume_pending(request, pending, authorization, None, business, "cancelled")
        except Exception:
            # 取消不写业务表，图恢复失败也不能让用户继续持有已消费的 token。
            logger.warning("取消确认时恢复图失败：trace_id=%s", pending.trace_id, exc_info=True)
        # 取消后关闭本轮任务，避免一直停在等待确认状态。
        await close_thread_task(request.app.state.pool, pending.thread_id, "cancelled")
    return {"ok": True, "data": {"cancelled": True}, "error": None}


@router.get("/traces")
async def tool_traces(
    request: Request, limit: int = Query(default=20, ge=1, le=100)
) -> dict:
    """返回最近工具调用记录，供开发联调与评估排查。"""
    business = BusinessAPI(request.app.state.http, request.app.state.settings.api_base_url)
    try:
        user = await business.get("/auth/session", request.headers.get("authorization", ""))
    except BusinessError as error:
        raise HTTPException(error.status_code or 502, error.message) from error
    if user.get("role") != "admin":
        raise HTTPException(403, "仅管理员可查询工具调用日志")
    try:
        return {"items": await recent_traces(request.app.state.pool, limit)}
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.get("/tasks")
async def tasks(
    request: Request, limit: int = Query(default=20, ge=1, le=100)
) -> dict:
    """返回当前登录用户最近的任务，按工单号串联消息、回执与最终单据。"""
    business = BusinessAPI(request.app.state.http, request.app.state.settings.api_base_url)
    try:
        user = await business.get("/auth/session", request.headers.get("authorization", ""))
    except BusinessError as error:
        raise HTTPException(error.status_code or 502, error.message) from error
    user_id = str(user.get("id") or "")
    if not user_id:
        raise HTTPException(401, "登录状态已失效，请重新登录")
    try:
        return {"items": await recent_tasks(request.app.state.pool, user_id, limit)}
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/documents", response_model=DocumentResponse, status_code=201)
async def upload_document(
    request: Request,
    file: UploadFile = File(description="UTF-8 文本或含文字层的 PDF"),
    chunk_size: int | None = Form(default=None, ge=50, le=10000),
    overlap: int | None = Form(default=None, ge=0, le=9999),
    version: str | None = Form(default=None, max_length=64),
    effective_from: str | None = Form(default=None, max_length=32),
) -> dict:
    """限制上传体积与片段数量，解析失败不创建数据库记录。"""
    settings = request.app.state.settings
    size = chunk_size if chunk_size is not None else settings.chunk_size
    shared = overlap if overlap is not None else settings.chunk_overlap
    try:
        if shared >= size:
            raise ValueError("overlap 必须小于 chunk_size")
        data = await file.read(settings.max_upload_bytes + 1)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(413, "上传文件超出大小限制")
        effective = (effective_from or "").strip()
        if effective:
            try:
                date.fromisoformat(effective)
            except ValueError as error:
                raise ValueError("effective_from 必须是 YYYY-MM-DD 日期") from error
        # 版本、生效期与文件摘要随文档保存，检索时按生效期过滤并支持审计。
        meta = {
            "version": (version or "").strip(),
            "effective_from": effective,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        filename = Path((file.filename or "document.txt").replace("\\", "/")).name
        text = await run_in_threadpool(extract_text, filename, data)
        # 先计算窗口上限，防止极大重叠在生成列表时耗尽内存。
        if len(text) > size + 1999 * (size - shared):
            raise HTTPException(413, "片段数超过 2000，请拆分文件或增大 chunk_size")
        chunks = split_text(text, size, shared)
        if len(chunks) > 2000:
            raise HTTPException(413, "片段数超过 2000，请拆分文件或增大 chunk_size")
        provider = create_embedding(settings, request.app.state.http)
        return await save_document(
            request.app.state.pool,
            provider,
            filename,
            file.content_type or "application/octet-stream",
            chunks,
            size,
            shared,
            meta,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error
    finally:
        await file.close()


@router.post("/search", response_model=SearchResponse)
async def search(body: SearchRequest, request: Request) -> dict:
    """显式调试检索接口，暂不将片段自动注入模型上下文。"""
    if not body.query.strip():
        raise HTTPException(422, "query 不能为空白")
    try:
        provider = create_embedding(request.app.state.settings, request.app.state.http)
        return await search_documents(request.app.state.pool, provider, body.query, body.top_k)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error
