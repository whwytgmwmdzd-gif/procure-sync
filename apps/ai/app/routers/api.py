"""AI 接口：知识库检索、Agent 工具对话、写操作确认与调用日志。"""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from langgraph.checkpoint.memory import MemorySaver
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from app.agent.graph import build_agent_graph, graph_config, resume_graph
from app.agent.runtime import build_graph_runtime
from app.prompts import SYSTEM_PROMPT_SPEC, TOOL_PROMPT_SPEC, prompt_version_for
from app.schemas.api import (
    ApprovalNotificationRequest,
    BadCaseRequest,
    CancelRequest,
    ChatRequest,
    ConfirmRequest,
    ConversationDetail,
    ConversationListResponse,
    DocumentResponse,
    FeedbackRequest,
    HandoffReplyRequest,
    HealthResponse,
    KnowledgeDocumentCreate,
    KnowledgeDocumentUpdate,
    KnowledgeReindexRequest,
    KnowledgeReviewRequest,
    KnowledgeRollbackRequest,
    MemoryCreate,
    MemorySettingsUpdate,
    MemoryUpdate,
    PreferenceUpdate,
    ReceiptResolveRequest,
    SearchRequest,
    SearchResponse,
    SupplierDraftCancelRequest,
    SupplierDraftConfirmRequest,
    SupplierDraftUpsertRequest,
    ToolToggleRequest,
    WriteDraftActionRequest,
    WriteDraftActiveActionRequest,
    WriteDraftUpsertRequest,
)
from app.services.agent import stream_agent
from app.services.business_api import BusinessAPI, BusinessError
from app.services.conversations import ConversationStore
from app.services.documents import extract_text, search_documents
from app.services.embedding import create_embedding
from app.services.handoffs import HANDOFF_STATUSES, HandoffStore
from app.services.history import build_history_plan, plan_history
from app.services.knowledge import (
    MAX_CHUNKS,
    UNSET,
    actor_from_user,
    archive_document,
    create_document,
    edit_document,
    get_document_detail,
    list_document_chunks,
    list_document_versions,
    list_documents,
    publish_document,
    reindex_document,
    review_document,
    rollback_document,
    submit_document,
)
from app.services.knowledge_access import (
    access_context_for_user,
    can_manage_knowledge,
    can_view_knowledge,
)
from app.services.memories import MemoryStore
from app.services.n8n_agent import stream_n8n_agent
from app.services.notifications import filter_unnotified, record_notified
from app.services.observability import (
    ObservabilityStore,
    RunObserver,
    build_bad_case_export_yaml,
    classify_run_outcome,
    persist_observer,
)
from app.services.preferences import PreferenceStore
from app.services.rag import retrieve_sources
from app.services.tasks import (
    attach_result,
    close_thread_task,
    finish_task,
    recent_tasks,
    start_task,
)
from app.services.tool_audit import ToolAuditStore, get_audit_store, safe_record_audit
from app.services.tool_receipts import ToolReceiptStore
from app.services.traces import recent_traces, record_trace
from app.services.write_drafts import (
    SupplierDraftStore,
    WriteDraftStore,
    confirmation_is_explicit,
)
from app.services.write_operations import get_operation
from app.skills import SkillTemplate, get_skill_registry
from app.tools.handlers import HANDLERS, failure
from app.tools.permissions import (
    APPROVAL_APPROVE,
    APPROVAL_REJECT,
    PURCHASE_REQUEST_CREATE,
    permissions_for_user,
)
from app.tools.registry import build_registry, openai_schema
from app.tools.settings import get_tool_settings_store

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
            await connection.execute("SELECT 1 FROM ai.document_versions LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.document_version_chunks LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.document_events LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.sessions LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.messages LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tool_traces LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.confirmations LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.write_drafts LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tool_receipts LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tool_audit_logs LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tool_settings LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tasks LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.runs LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.spans LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.feedback LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.bad_cases LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.user_preferences LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.user_memories LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.memory_settings LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.handoffs LIMIT 0")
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


def _is_handoff_manager(user: dict[str, Any] | None) -> bool:
    """沿用审批权限作为人工客服权限，管理员始终可跨部门处理。"""
    if not user:
        return False
    if str(user.get("role") or "") == "admin":
        return True
    permissions = user.get("permissions")
    if isinstance(permissions, (list, tuple, set, frozenset)):
        return "approvals:view" in {str(item) for item in permissions}
    return str(user.get("role") or "") in {"approver", "admin"}


def _handoff_department_scope(user: dict[str, Any]) -> str:
    """管理员或跨部门权限返回空串，其余客服只能看本部门队列。"""
    if str(user.get("role") or "") == "admin":
        return ""
    permissions = user.get("permissions")
    if isinstance(permissions, (list, tuple, set, frozenset)) and (
        "data:all-departments" in {str(item) for item in permissions}
    ):
        return ""
    return str(user.get("department") or "未分配部门")


def _can_access_handoff(user: dict[str, Any], item: dict[str, Any]) -> bool:
    """所有者可查看自己的记录，人工客服还需部门范围匹配。"""
    user_id = str(user.get("id") or "")
    if user_id and user_id == str(item.get("user_id") or ""):
        return True
    if not _is_handoff_manager(user):
        return False
    department = _handoff_department_scope(user)
    return not department or department == str(item.get("department") or "")


async def _load_memory_context(
    request: Request,
    *,
    settings: Any,
    user_id: str,
    query: str,
    deadline: float,
    observer: Any,
) -> tuple[list[dict[str, Any]], bool, MemoryStore | None, Any, bool]:
    """按当前用户检索长期记忆；返回注入项、是否命中、仓储、向量提供方与用户开关。"""
    if not user_id or not settings.memory_enabled or not query.strip():
        return [], False, None, None, False
    store = MemoryStore(
        request.app.state.pool,
        max_content_chars=settings.memory_max_content_chars,
        max_items=settings.memory_max_items,
    )
    started_at = datetime.now(UTC)
    started = time.perf_counter()
    try:
        enabled = (await store.get_settings(user_id))["enabled"]
        if not enabled:
            return [], False, store, None, False
        provider = create_embedding(settings, request.app.state.http)
        async with asyncio.timeout(
            min(2.5, max(0.001, deadline - time.monotonic()))
        ):
            items = await store.search(
                user_id,
                query,
                provider,
                top_k=settings.memory_top_k,
                min_similarity=settings.memory_min_similarity,
            )
        selected: list[dict[str, Any]] = []
        used_chars = 0
        for item in items:
            remaining = settings.memory_max_chars - used_chars
            if remaining <= 0:
                break
            content = str(item.get("content") or "").strip()[:remaining]
            if not content:
                continue
            # 检查点只保留提示词需要的字段，避免把时间戳等完整数据库行写入图状态。
            selected.append(
                {
                    "kind": str(item.get("kind") or ""),
                    "kind_label": str(item.get("kind_label") or ""),
                    "content": content,
                    "similarity": item.get("similarity"),
                }
            )
            used_chars += len(content)
        observer.add_span(
            "retrieval",
            "memory.retrieval",
            started_at=started_at,
            ended_at=datetime.now(UTC),
            duration_ms=int((time.perf_counter() - started) * 1000),
            attributes={
                "used": bool(selected),
                "count": len(selected),
                "top_k": settings.memory_top_k,
            },
        )
        return selected, bool(selected), store, provider, True
    except Exception as error:
        # 记忆是增强能力，不能因向量服务或表缺失影响知识库、工具与 SSE。
        logger.info("长期记忆检索失败，本轮按无记忆处理：%s", type(error).__name__)
        observer.add_span(
            "retrieval",
            "memory.retrieval",
            started_at=started_at,
            ended_at=datetime.now(UTC),
            duration_ms=int((time.perf_counter() - started) * 1000),
            status="fallback",
            error={"type": type(error).__name__, "message": str(error)[:200]},
            attributes={"used": False, "count": 0},
        )
        # 向量或数据库异常时保留仓储与开关状态，记忆工具仍可给出明确的可用性反馈。
        return [], False, store, None, True


async def _checkpoint_info(request: Request, thread_id: str) -> dict[str, Any]:
    """读取检查点是否存在及下一个节点，不返回状态原文中的业务内容。"""
    if not thread_id:
        return {"exists": False, "next": [], "checkpoint_id": ""}
    try:
        graph = build_agent_graph(
            request.app.state.checkpointer or MemorySaver(),
            request.app.state.settings,
        )
        snapshot = await graph.aget_state(
            {"configurable": {"thread_id": thread_id}}
        )
        config = snapshot.config or {}
        configurable = config.get("configurable") or {}
        return {
            "exists": bool(snapshot.values),
            "next": list(snapshot.next or []),
            "checkpoint_id": str(configurable.get("checkpoint_id") or ""),
        }
    except Exception:
        logger.info("读取转人工检查点信息失败：thread_id=%s", thread_id, exc_info=True)
        return {"exists": False, "next": [], "checkpoint_id": ""}


def _verify_n8n_bridge(request: Request) -> None:
    """只允许持有共享桥接密钥的 n8n 工具修改写操作草稿。"""
    expected = request.app.state.settings.n8n_bridge_token.get_secret_value()
    provided = request.headers.get("x-bridge-token", "")
    if not expected or not provided or not secrets.compare_digest(expected, provided):
        raise HTTPException(401, "n8n 桥接鉴权失败")


def _verify_legacy_write_bridge(request: Request) -> None:
    """旧版多轮写草稿已下线，仅保留显式开关供迁移排障时临时恢复。"""
    _verify_n8n_bridge(request)
    if not request.app.state.settings.legacy_write_drafts_enabled:
        raise HTTPException(
            410,
            "n8n 写草稿接口已下线，请改走主 Agent 的确认与回执链路。",
        )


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


async def _admin_user(request: Request) -> dict[str, Any]:
    """AI 管理接口沿用管理员角色校验，不复用普通用户的业务数据权限。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    if str(user.get("role") or "") != "admin":
        raise HTTPException(403, "仅管理员可访问 AI 管理与运行数据")
    return user


async def _optional_actor(request: Request) -> dict[str, Any]:
    """拒绝或取消路径尽量解析当前账号；会话失效时不阻断审计留痕。"""
    try:
        return await _login_user(request, request.headers.get("authorization", ""))
    except HTTPException:
        return {}


async def _record_confirmation_audit(
    request: Request,
    pending: Any | None,
    user: dict[str, Any] | None,
    *,
    action: str,
    allowed: bool,
    result_status: str,
    confirmation_status: str,
    deny_reason: str = "",
    result: Any = None,
    error: Any = None,
    receipt: dict[str, Any] | None = None,
    tool_name: str = "",
    source: str = "chat",
    client: str = "",
    run_id: str = "",
) -> None:
    """写入确认门禁审计；审计仓库异常只记日志，不影响确认或取消返回。"""
    store: ToolAuditStore = getattr(request.app.state, "audit_store", None) or get_audit_store()
    actor = user or {}
    resolved_tool = str(getattr(pending, "tool_name", "") or tool_name or "write_confirmation")
    # 过期重放时原凭证已被删除，仍需用本次调用运行号留下可追溯审计。
    resolved_run_id = run_id or str(getattr(pending, "trace_id", "") or "")
    error_payload = error if isinstance(error, dict) else {}
    # 只有真正通过确认门禁的动作才写确认人，取消、拒绝和失效仍由 user_id 标识操作账号。
    confirmed = confirmation_status == "confirmed"
    await safe_record_audit(
        store,
        user_id=str(actor.get("id") or ""),
        user_name=str(actor.get("displayName") or actor.get("name") or ""),
        role=str(actor.get("role") or ""),
        department=str(actor.get("department") or ""),
        tool_name=resolved_tool,
        display=resolved_tool,
        read_write="write",
        action=action,
        arguments=getattr(pending, "preview", None) or {},
        result_status=result_status,
        result=result if result is not None else {"ok": False, "error": error_payload},
        error_message=str(error_payload.get("message") or ""),
        confirmation_required=True,
        confirmation_status=confirmation_status,
        confirmed_by=str(actor.get("id") or "") if confirmed else "",
        confirmed_by_name=(
            str(actor.get("displayName") or actor.get("name") or "") if confirmed else ""
        ),
        confirmed_role=str(actor.get("role") or "") if confirmed else "",
        confirmed_department=str(actor.get("department") or "") if confirmed else "",
        confirmed_at=datetime.now(UTC) if confirmed and actor else None,
        run_id=resolved_run_id,
        trace_id=resolved_run_id,
        thread_id=str(getattr(pending, "thread_id", "") or ""),
        receipt_id=str((receipt or {}).get("id") or ""),
        source_scope=str((receipt or {}).get("source_scope") or ""),
        source=source,
        client=client,
        allowed=allowed,
        deny_reason=deny_reason,
    )


async def record_confirmation_audit(
    request: Request,
    pending: Any | None,
    user: dict[str, Any] | None,
    **fields: Any,
) -> None:
    """供网页与 MCP 复用的确认门禁审计入口，默认来源保持 chat。"""
    await _record_confirmation_audit(request, pending, user, **fields)


def _normalized_time_range(
    start: datetime | None,
    end: datetime | None,
    days: int,
) -> tuple[datetime, datetime]:
    """补齐默认近 7 天范围，并把无时区参数按 UTC 处理。"""

    def to_utc(value: datetime | None) -> datetime | None:
        """把查询参数转换为带 UTC 时区的时间。"""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    resolved_end = to_utc(end) or datetime.now(UTC)
    resolved_start = to_utc(start) or resolved_end - timedelta(days=max(1, days))
    if resolved_start > resolved_end:
        raise HTTPException(422, "开始时间不能晚于结束时间")
    return resolved_start, resolved_end


async def _knowledge_user(
    request: Request,
    *,
    manage: bool = False,
) -> dict[str, Any]:
    """知识库管理接口统一复用登录会话，并按 knowledge 权限点二次校验。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    allowed = can_manage_knowledge(user) if manage else can_view_knowledge(user)
    if not allowed:
        raise HTTPException(403, "当前账号没有知识库管理权限")
    return user


async def _optional_session_user(request: Request) -> dict[str, Any] | None:
    """调试检索允许匿名访问；令牌有效时才启用受限文档权限判断。"""
    authorization = request.headers.get("authorization", "")
    if not authorization:
        return None
    try:
        return await _login_user(request, authorization)
    except HTTPException as error:
        logger.info("检索接口登录会话无效，按匿名可见范围处理：%s", error.detail)
        return None


def _parse_string_list(value: Any) -> list[str]:
    """兼容表单中的 JSON 数组和逗号分隔角色/部门列表。"""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except ValueError as error:
            raise ValueError("角色/部门列表必须是合法 JSON 数组") from error
        if not isinstance(parsed, list):
            raise ValueError("角色/部门列表必须是数组")
        return [str(item).strip() for item in parsed if str(item).strip()]
    return [item.strip() for item in text.split(",") if item.strip()]


def _parse_meta_value(value: Any) -> dict[str, Any]:
    """解析表单中的 JSON 对象元数据；空值返回空对象。"""
    if value is None or value == "":
        return {}
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value))
    except ValueError as error:
        raise ValueError("meta 必须是合法 JSON 对象") from error
    if not isinstance(parsed, dict):
        raise ValueError("meta 必须是 JSON 对象")
    return parsed


async def _read_upload(settings, item: Any) -> tuple[str, bytes, str]:
    """读取表单上传文件并返回文件名、字节和媒体类型，同时限制大小。"""
    filename = Path((str(getattr(item, "filename", "") or "document.txt")).replace("\\", "/")).name
    data = await item.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "上传文件超出大小限制")
    content_type = str(getattr(item, "content_type", "") or "")
    suffix = Path(filename).suffix.lower()
    if not content_type or content_type == "application/octet-stream":
        content_type = {
            ".md": "text/markdown",
            ".txt": "text/plain",
            ".pdf": "application/pdf",
        }.get(suffix, "application/octet-stream")
    await item.close()
    return filename, data, content_type


async def _knowledge_create_payload(request: Request) -> dict[str, Any]:
    """解析新建请求，同时支持 JSON 正文和 multipart 文件上传。"""
    settings = request.app.state.settings
    content_type_header = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type_header:
        form = await request.form()
        file_item = form.get("file")
        if file_item is not None and getattr(file_item, "filename", ""):
            filename, data, content_type = await _read_upload(settings, file_item)
            text = await run_in_threadpool(extract_text, filename, data)
            content = text
            source_content_type = str(form.get("content_type") or content_type)
        else:
            filename = str(form.get("filename") or "").strip()
            content = str(form.get("content") or "")
            source_content_type = str(
                form.get("content_type")
                or (Path(filename).suffix.lower() == ".md" and "text/markdown")
                or "text/plain"
            )
        try:
            return {
                "filename": filename,
                "content": content,
                "content_type": source_content_type,
                "chunk_size": int(form["chunk_size"]) if form.get("chunk_size") else None,
                "overlap": int(form["overlap"]) if form.get("overlap") else None,
                "legacy_version": str(form.get("version") or "").strip(),
                "department": str(form.get("department") or "").strip(),
                "visibility_scope": str(form.get("visibility_scope") or "all"),
                "visibility_roles": _parse_string_list(form.get("visibility_roles")),
                "visibility_departments": _parse_string_list(
                    form.get("visibility_departments")
                ),
                "effective_from": str(form.get("effective_from") or "").strip() or None,
                "expires_at": str(form.get("expires_at") or "").strip() or None,
                "meta": _parse_meta_value(form.get("meta")),
            }
        except (TypeError, ValueError) as error:
            if isinstance(error, ValueError):
                raise
            raise ValueError("切块参数必须是整数") from error
        finally:
            await form.close()
    try:
        raw = await request.json()
    except ValueError as error:
        raise ValueError("请求体必须是 JSON 或 multipart 表单") from error
    body = KnowledgeDocumentCreate.model_validate(raw)
    return {
        **body.model_dump(exclude={"version"}),
        "legacy_version": body.version.strip(),
    }


async def _knowledge_update_payload(request: Request) -> dict[str, Any]:
    """解析编辑请求；未出现的字段保持 UNSET，与显式清空日期区分。"""
    settings = request.app.state.settings
    content_type_header = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type_header:
        form = await request.form()
        payload: dict[str, Any] = {}
        try:
            file_item = form.get("file")
            if file_item is not None and getattr(file_item, "filename", ""):
                filename, data, content_type = await _read_upload(settings, file_item)
                text = await run_in_threadpool(extract_text, filename, data)
                payload["filename"] = str(form.get("filename") or filename).strip()
                payload["content"] = text
                payload["content_type"] = content_type
            for key in (
                "filename",
                "content",
                "content_type",
                "department",
                "visibility_scope",
                "effective_from",
                "expires_at",
            ):
                if key in form and key not in payload:
                    payload[key] = str(form.get(key) or "").strip()
            for key in ("visibility_roles", "visibility_departments"):
                if key in form:
                    payload[key] = _parse_string_list(form.get(key))
            for key in ("chunk_size", "overlap"):
                if form.get(key) not in (None, ""):
                    try:
                        payload[key] = int(form.get(key))
                    except (TypeError, ValueError) as error:
                        raise ValueError(f"{key} 必须是整数") from error
                elif key in form:
                    payload[key] = None
            if "meta" in form:
                payload["meta"] = _parse_meta_value(form.get("meta"))
            return payload
        finally:
            await form.close()
    try:
        raw = await request.json()
    except ValueError as error:
        raise ValueError("请求体必须是 JSON 或 multipart 表单") from error
    body = KnowledgeDocumentUpdate.model_validate(raw)
    result: dict[str, Any] = {}
    for key in body.model_fields_set:
        value = getattr(body, key)
        if key in {"effective_from", "expires_at"} and value is None:
            result[key] = ""
        else:
            result[key] = value
    return result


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
    _verify_legacy_write_bridge(request)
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
    _verify_legacy_write_bridge(request)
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
    _verify_legacy_write_bridge(request)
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
    _verify_legacy_write_bridge(request)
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
    _verify_legacy_write_bridge(request)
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
    _verify_legacy_write_bridge(request)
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
    _verify_legacy_write_bridge(request)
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
    _verify_legacy_write_bridge(request)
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


@router.get("/memories/settings")
async def get_memory_settings(request: Request) -> dict:
    """返回当前账号的长期记忆开关；关闭只停止使用，不删除已有内容。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        store = MemoryStore(request.app.state.pool)
        return {"item": await store.get_settings(str(user.get("id") or ""))}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 长期记忆数据库暂不可用") from error


@router.put("/memories/settings")
async def put_memory_settings(body: MemorySettingsUpdate, request: Request) -> dict:
    """开启或关闭长期记忆，已有记忆保留并可继续查看和删除。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        store = MemoryStore(request.app.state.pool)
        item = await store.set_enabled(
            str(user.get("id") or ""),
            body.enabled,
        )
        return {"item": item}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 长期记忆数据库暂不可用") from error


@router.get("/memories")
async def list_memories(
    request: Request,
    kind: str = Query(default="", max_length=32),
    keyword: str = Query(default="", max_length=200),
) -> dict:
    """只列出当前账号的记忆，支持类型与正文关键字过滤。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        store = MemoryStore(request.app.state.pool)
        items = await store.list(
            str(user.get("id") or ""),
            kind=kind,
            keyword=keyword,
        )
        return {"items": items}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 长期记忆数据库暂不可用") from error


@router.post("/memories", status_code=201)
async def create_memory(body: MemoryCreate, request: Request) -> dict:
    """用户手动新增长期记忆；内容必须通过长度与敏感信息校验。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        settings = request.app.state.settings
        provider = create_embedding(settings, request.app.state.http)
        store = MemoryStore(
            request.app.state.pool,
            max_content_chars=settings.memory_max_content_chars,
            max_items=settings.memory_max_items,
        )
        item = await store.create(
            str(user.get("id") or ""),
            kind=body.kind,
            content=body.content,
            provider=provider,
            source="manual",
            automatic=False,
        )
        return {"item": item}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 长期记忆数据库暂不可用") from error


@router.put("/memories/{memory_id}")
async def update_memory(memory_id: str, body: MemoryUpdate, request: Request) -> dict:
    """编辑自己的记忆；正文变更时重新嵌入并保留用户隔离。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        settings = request.app.state.settings
        provider = create_embedding(settings, request.app.state.http)
        store = MemoryStore(
            request.app.state.pool,
            max_content_chars=settings.memory_max_content_chars,
            max_items=settings.memory_max_items,
        )
        item = await store.update(
            str(user.get("id") or ""),
            memory_id,
            kind=body.kind,
            content=body.content,
            provider=provider,
        )
        if item is None:
            raise HTTPException(404, "记忆不存在")
        return {"item": item}
    except HTTPException:
        raise
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 长期记忆数据库暂不可用") from error


@router.delete("/memories/{memory_id}", status_code=204)
async def delete_memory(memory_id: str, request: Request) -> None:
    """按 ID 删除自己的记忆；其他账号的同 ID 记录仍不可见。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        deleted = await MemoryStore(request.app.state.pool).delete(
            str(user.get("id") or ""),
            memory_id,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 长期记忆数据库暂不可用") from error
    if not deleted:
        raise HTTPException(404, "记忆不存在")


@router.delete("/memories")
async def clear_memories(
    request: Request,
    keyword: str = Query(default="", max_length=200),
) -> dict:
    """清空当前账号全部记忆，或按关键字批量清理匹配内容。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        deleted = await MemoryStore(request.app.state.pool).clear(
            str(user.get("id") or ""),
            keyword=keyword,
        )
        return {"deleted": deleted}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 长期记忆数据库暂不可用") from error


def _handoff_status_filter(status: str) -> str:
    """把未知筛选值视为不过滤，避免前端旧枚举导致整个队列 422。"""
    value = str(status or "").strip()
    return value if value in HANDOFF_STATUSES else ""


@router.get("/handoffs")
async def list_my_handoffs(
    request: Request,
    status: str = Query(default="", max_length=32),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    """普通用户只能查看自己发起的转人工记录和处理进度。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        items = await HandoffStore(request.app.state.pool).list_for_user(
            str(user.get("id") or ""),
            status=_handoff_status_filter(status),
            limit=limit,
        )
        return {"items": items}
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "转人工记录数据库暂不可用") from error


@router.get("/handoffs/queue")
async def list_handoff_queue(
    request: Request,
    status: str = Query(default="", max_length=32),
    department: str = Query(default="", max_length=64),
    limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    """管理员或具备审批查看权限的客服查看队列，非管理员受部门范围限制。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    if not _is_handoff_manager(user):
        raise HTTPException(403, "仅管理员或客服角色可处理转人工队列")
    # 部门范围留空表示可跨部门；否则强制覆盖查询参数，防止越权筛选。
    scope = _handoff_department_scope(user)
    try:
        items = await HandoffStore(request.app.state.pool).list_queue(
            status=_handoff_status_filter(status),
            department=scope or department,
            limit=limit,
        )
        return {
            "items": items,
            "scope": {"department": scope, "cross_department": not scope},
        }
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "转人工记录数据库暂不可用") from error


@router.get("/handoffs/{handoff_id}")
async def get_handoff(handoff_id: str, request: Request) -> dict:
    """所有者或授权客服可查看记录摘要与检查点是否存在。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    try:
        store = HandoffStore(request.app.state.pool)
        item = await store.get(handoff_id)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "转人工记录数据库暂不可用") from error
    if item is None:
        raise HTTPException(404, "转人工记录不存在")
    if not _can_access_handoff(user, item):
        raise HTTPException(403, "无权查看该转人工记录")
    return {
        "item": item,
        "checkpoint": await _checkpoint_info(request, item["thread_id"]),
    }


@router.post("/handoffs/{handoff_id}/reply")
async def reply_handoff(
    handoff_id: str,
    body: HandoffReplyRequest,
    request: Request,
) -> dict:
    """人工客服提交回复后从检查点恢复图，把回复写入记录与会话历史。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    if not _is_handoff_manager(user):
        raise HTTPException(403, "仅管理员或客服角色可回复转人工")
    settings = request.app.state.settings
    store = HandoffStore(request.app.state.pool)
    try:
        item = await store.get(handoff_id)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "转人工记录数据库暂不可用") from error
    if item is None:
        raise HTTPException(404, "转人工记录不存在")
    if not _can_access_handoff(user, item):
        raise HTTPException(403, "无权处理该转人工记录")
    if item["status"] != "waiting_human":
        raise HTTPException(409, "该记录已被处理或正在恢复")
    reply_text = body.reply.strip()
    if not reply_text:
        raise HTTPException(422, "人工回复不能为空")
    assigned_name = str(user.get("displayName") or user.get("name") or "人工客服")
    claimed = await store.claim(
        handoff_id,
        assigned_id=str(user.get("id") or ""),
        assigned_name=assigned_name,
        reply=reply_text,
    )
    if claimed is None:
        raise HTTPException(409, "该记录已被其他客服领取")
    # 恢复运行不携带任何业务令牌：人工回复节点只读写检查点与转人工记录。
    handoff_user = {
        "id": item["user_id"],
        "displayName": item["user_name"],
        "role": item["user_role"],
        "department": item["department"],
    }
    observer = RunObserver(
        str(item.get("run_id") or item["id"]),
        thread_id=item["thread_id"],
        user_id=item["user_id"],
        conversation_id=item["conversation_id"],
        title=item["summary"][:120],
        prompt_version=f"{SYSTEM_PROMPT_SPEC.label},{TOOL_PROMPT_SPEC.label}",
        metadata={"handoff_id": item["id"], "mode": "handoff_reply"},
    )
    runtime = build_graph_runtime(
        settings,
        request.app.state.http,
        request.app.state.pool,
        request.app.state.confirmations,
        "",
        handoff_user,
        deadline=time.monotonic() + settings.agent_timeout_seconds,
        thread_id=item["thread_id"],
        observer=observer,
        handoffs=store,
        memory_enabled=bool(settings.memory_enabled),
    )
    graph = build_agent_graph(
        request.app.state.checkpointer or MemorySaver(),
        settings,
    )
    try:
        values = await resume_graph(
            graph,
            graph_config(item["thread_id"], runtime),
            {"reply": reply_text, "assigned_name": assigned_name},
            settings.agent_timeout_seconds,
        )
    except Exception as error:
        logger.warning("恢复转人工会话失败：id=%s", handoff_id, exc_info=True)
        await store.reset_waiting(handoff_id)
        raise HTTPException(503, "恢复转人工会话失败，记录已退回等待") from error
    if values is None:
        # 检查点丢失时明确失败并允许其他客服重试，不能伪造成已回复。
        await store.reset_waiting(handoff_id)
        raise HTTPException(409, "检查点不存在或已结束，记录已退回等待")
    final_text = str(values.get("final_text") or "").strip()
    if not final_text:
        final_text = f"{assigned_name}回复：{reply_text}"
    closed = await store.close(handoff_id, reply=reply_text)
    # 原聊天任务停在 waiting_human，人工处理后回写为完成，避免任务列表长期挂起。
    await close_thread_task(
        request.app.state.pool,
        item["thread_id"],
        "completed",
        "handoff_resumed",
    )
    conversation_store: ConversationStore | None = getattr(
        request.app.state, "conversations", None
    )
    if conversation_store and item["conversation_id"]:
        try:
            await conversation_store.append_message(
                item["user_id"],
                item["conversation_id"],
                "assistant",
                final_text,
                {
                    "kind": "handoff_reply",
                    "handoff_id": item["id"],
                    "run_id": item["run_id"],
                    "assigned_name": assigned_name,
                },
            )
        except (DatabaseError, PoolTimeout):
            logger.warning("保存人工回复到会话失败：id=%s", handoff_id, exc_info=True)
    await persist_observer(
        request.app.state.pool,
        observer,
        "completed",
        "handoff_resumed",
        None,
    )
    return {"item": closed or claimed, "reply": final_text}


@router.get("/skills")
async def list_skills(request: Request) -> dict:
    """返回当前账号可用技能摘要；匿名只返回无需业务工具的技能。"""
    # 列表接口允许匿名读取，令牌有效时才按角色与权限过滤可用技能。
    user = await _optional_session_user(request)
    settings = request.app.state.settings
    registry = get_skill_registry(settings.skills_dir or None)
    return {
        "items": [skill.public_view() for skill in registry.available_for(user)]
    }


@router.post("/chat")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    """先检索知识库，再交给 Agent 循环调用工具并流式返回。"""
    settings = request.app.state.settings
    authorization = request.headers.get("authorization", "")
    skill: SkillTemplate | None = None
    prefetched_user: dict[str, Any] | None = None
    prefetched_session_warning = ""
    if body.skill_id:
        # 未知或停用技能在开始 SSE 之前返回明确 HTTP 错误，便于前端直接提示。
        if settings.agent_backend != "python":
            # n8n 分支不经过本服务的提示词、工具白名单与知识范围约束，宁可明确拒绝。
            raise HTTPException(
                422, "当前助手后端不支持 Skill 模板，请使用通用模式或切换 Python 后端。"
            )
        registry = get_skill_registry(settings.skills_dir or None)
        skill = registry.get(body.skill_id)
        if skill is None:
            raise HTTPException(404, f"技能不存在：{body.skill_id}")
        if not skill.enabled:
            raise HTTPException(403, f"技能「{skill.name}」已停用，请选择其他技能。")
        if authorization:
            # 技能可用范围依赖当前账号权限，预检一次会话并在流内复用结果。
            try:
                async with asyncio.timeout(min(3.0, settings.agent_timeout_seconds)):
                    prefetched_user = await BusinessAPI(
                        request.app.state.http, settings.api_base_url
                    ).session(authorization)
            except TimeoutError:
                prefetched_session_warning = "登录状态校验超时，本轮未开放业务工具。"
            except BusinessError as error:
                prefetched_session_warning = (
                    "登录状态已失效，本轮仅提供通用问答。"
                    if error.code == "unauthorized"
                    else "登录状态校验失败，本轮未开放业务工具。"
                )
            except httpx.HTTPError:
                prefetched_session_warning = "业务服务不可用，本轮未开放业务工具。"
        if not registry.is_available(skill, prefetched_user):
            raise HTTPException(
                403,
                f"当前账号无权使用技能「{skill.name}」，请登录具备权限的账号后重试。",
            )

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
        user: dict | None = prefetched_user if body.skill_id else None
        if body.skill_id:
            # 选择技能时已在流前完成会话预检，这里复用结果并补齐原告警语义。
            if prefetched_session_warning:
                yield sse_event(
                    "warning", {"message": prefetched_session_warning}
                )
        elif authorization:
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
        prompt_version = prompt_version_for(skill)
        # 任务记录允许在没有会话历史时独立存在，只要有数据库与登录用户。
        if user_id and getattr(request.app.state, "pool", None):
            await start_task(
                request.app.state.pool,
                task_id,
                thread_id,
                user_id,
                latest_user_text,
                prompt_version,
            )
        # 运行元数据记录技能标识与版本；未选择技能时不添加额外字段。
        observer_metadata: dict[str, Any] = {
            "question": latest_user_text[:4000],
            "use_knowledge_base": body.use_knowledge_base,
            "backend": settings.agent_backend,
            "model": settings.llm_model if settings.llm_configured else "mock",
        }
        if skill is not None:
            observer_metadata.update(
                {
                    "skill_id": skill.id,
                    "skill_version": skill.version,
                    "skill_name": skill.name,
                }
            )
        # 运行与任务共用 UUID；观测采集先写内存，结束时一次性落库，失败不阻断回答。
        observer = RunObserver(
            task_id,
            thread_id=thread_id,
            user_id=user_id,
            conversation_id=conversation_id,
            title=latest_user_text,
            prompt_version=prompt_version,
            metadata=observer_metadata,
        )
        assistant_text = ""
        assistant_message_id = ""
        collected_sources: list[dict[str, Any]] = []
        collected_warning = ""
        confirmation_expired = False
        pending_confirmation = False
        # 转人工会在检查点中断，本轮没有 done 帧，需要单独标记等待人工状态。
        handoff_pending = False
        assistant_persisted = False
        stop_reason = ""
        run_error: dict[str, Any] | None = None
        client_disconnected = False

        async def persist_assistant() -> str:
            """在发送 DONE 前保存本轮回复，客户端主动断开时也会尽力落库。"""
            nonlocal assistant_persisted, assistant_message_id
            if assistant_persisted or not persistence_ready or not conversation_id or not user_id:
                return assistant_message_id
            assistant_persisted = True
            content = assistant_text.strip()[:30000]
            kind = "chat"
            if not content and confirmation_expired:
                # 一次性确认令牌不进入历史，只保留可理解的失效说明。
                content = "本轮生成了待确认写操作，确认凭证不会写入历史，请重新发起。"
                kind = "confirmation_expired"
            if not content and not collected_sources and not collected_warning:
                return ""
            try:
                stored = await conversation_store.append_message(
                    user_id,
                    conversation_id,
                    "assistant",
                    content,
                    {
                        "kind": kind,
                        "sources": collected_sources,
                        "warning": collected_warning,
                        "task_id": task_id,
                        "run_id": task_id,
                    },
                )
                if isinstance(stored, str) and stored:
                    assistant_message_id = stored
                    observer.set_message_id(stored)
            except (DatabaseError, PoolTimeout):
                logger.warning("保存 AI 助手消息失败", exc_info=True)
            except Exception:
                logger.exception("保存 AI 助手消息出现未预期异常")
            return assistant_message_id

        # 前端保存该值并在后续轮次回传，确认恢复才能找到同一个检查点线程。
        try:
            yield sse_event("thread", {"thread_id": client_thread_id})
            # 运行 ID 随聊天开始下发，前端可把助手消息反馈关联到完整时间线。
            yield sse_event(
                "run",
                {"run_id": task_id, "thread_id": client_thread_id},
            )
            if skill is not None:
                # 前端据此回显当前技能与版本，避免只依赖本地选择状态。
                yield sse_event(
                    "skill",
                    {
                        "id": skill.id,
                        "name": skill.name,
                        "version": skill.version,
                    },
                )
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
                    stop_reason = "unauthorized"
                    run_error = {
                        "code": "unauthorized",
                        "message": "登录状态已失效，请重新登录后使用 n8n 助手。",
                    }
                    yield sse_error("unauthorized", run_error["message"])
                    message_id = await persist_assistant()
                    if message_id:
                        yield sse_event("message", {"id": message_id})
                    yield "data: [DONE]\n\n"
                    return
                n8n_started_at = datetime.now(UTC)
                n8n_started = time.perf_counter()
                n8n_status = "ok"
                n8n_error: dict[str, Any] | None = None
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
                                client_disconnected = True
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
                            elif name == "error":
                                run_error = {
                                    "code": str(payload.get("code") or "n8n_failed"),
                                    "message": str(payload.get("message") or ""),
                                }
                            yield sse_event(name, payload)
                except TimeoutError:
                    assistant_text += timeout_message
                    yield sse_event("token", {"content": timeout_message})
                    stop_reason = "timeout"
                    n8n_status = "timeout"
                    n8n_error = {"code": "timeout", "message": timeout_message}
                    run_error = n8n_error
                except Exception:
                    logger.exception("n8n 工作流桥接失败：thread_id=%s", thread_id)
                    yield sse_error("n8n_failed", "n8n 工作流处理失败，请稍后重试。")
                    stop_reason = "n8n_failed"
                    n8n_status = "error"
                    n8n_error = {
                        "code": "n8n_failed",
                        "message": "n8n 工作流处理失败，请稍后重试。",
                    }
                    run_error = n8n_error
                finally:
                    observer.add_span(
                        "node",
                        "n8n.agent",
                        started_at=n8n_started_at,
                        ended_at=datetime.now(UTC),
                        duration_ms=int((time.perf_counter() - n8n_started) * 1000),
                        status=n8n_status,
                        error=n8n_error,
                        attributes={"backend": "n8n"},
                    )
                message_id = await persist_assistant()
                if message_id:
                    yield sse_event("message", {"id": message_id})
                yield "data: [DONE]\n\n"
                return

            query = latest_user_text
            # 长期记忆先于知识库检索：失败静默，成功只注入简短偏好段落。
            (
                memory_items,
                memory_used,
                memory_store,
                memory_provider,
                memory_enabled,
            ) = await _load_memory_context(
                request,
                settings=settings,
                user_id=user_id,
                query=query,
                deadline=deadline,
                observer=observer,
            )
            if user_id:
                # 只回传是否使用与记忆类型，不把记忆原文再次发给前端或写入日志。
                yield sse_event(
                    "memory",
                    {
                        "used": memory_used,
                        "count": len(memory_items),
                        "kinds": sorted(
                            {str(item.get("kind") or "") for item in memory_items}
                        ),
                    },
                )
            hits: list[dict] = []
            if body.use_knowledge_base and query:
                retrieval_started_at = datetime.now(UTC)
                retrieval_started = time.perf_counter()
                retrieval_timings: dict[str, int] = {}
                try:
                    provider = create_embedding(settings, request.app.state.http)
                    # 检索身份来自本轮已核验的登录会话，匿名用户只能看到全员可见文档。
                    retrieval_access = access_context_for_user(user)
                    retrieval_attributes: dict[str, Any] = {
                        "hits": 0,
                        "sources": 0,
                        "top_k": settings.kb_top_k,
                    }
                    if skill is not None:
                        retrieval_attributes.update(
                            {"skill_id": skill.id, "skill_version": skill.version}
                        )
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
                            access=retrieval_access,
                            timings=retrieval_timings,
                            knowledge_scope=(
                                skill.knowledge_scope if skill is not None else None
                            ),
                        ),
                        timeout=max(0.001, deadline - time.monotonic()),
                    )
                    retrieval_attributes.update(
                        {"hits": len(hits), "sources": len(sources)}
                    )
                    observer.add_span(
                        "retrieval",
                        "retrieval.total",
                        started_at=retrieval_started_at,
                        ended_at=datetime.now(UTC),
                        duration_ms=int((time.perf_counter() - retrieval_started) * 1000),
                        attributes=retrieval_attributes,
                    )
                    for stage in ("rewrite", "search", "rerank"):
                        if stage in retrieval_timings:
                            observer.add_span(
                                "retrieval",
                                f"retrieval.{stage}",
                                duration_ms=retrieval_timings[stage],
                                attributes={"stage": stage},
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
                ) as error:
                    observer.add_span(
                        "retrieval",
                        "retrieval.total",
                        started_at=retrieval_started_at,
                        ended_at=datetime.now(UTC),
                        duration_ms=int((time.perf_counter() - retrieval_started) * 1000),
                        status="fallback",
                        error={
                            "type": type(error).__name__,
                            "message": str(error)[:500],
                        },
                        attributes={
                            "fallback": True,
                            "top_k": settings.kb_top_k,
                            **(
                                {"skill_id": skill.id, "skill_version": skill.version}
                                if skill is not None
                                else {}
                            ),
                        },
                    )
                    collected_warning = "知识库检索失败，本轮仅使用通用对话。"
                    yield sse_event("warning", {"message": collected_warning})
                except TimeoutError as error:
                    observer.add_span(
                        "retrieval",
                        "retrieval.total",
                        started_at=retrieval_started_at,
                        ended_at=datetime.now(UTC),
                        duration_ms=int((time.perf_counter() - retrieval_started) * 1000),
                        status="timeout",
                        error={"type": type(error).__name__, "message": "检索超时"},
                        attributes={
                            "fallback": False,
                            "top_k": settings.kb_top_k,
                            **(
                                {"skill_id": skill.id, "skill_version": skill.version}
                                if skill is not None
                                else {}
                            ),
                        },
                    )
                    assistant_text += timeout_message
                    yield sse_event("token", {"content": timeout_message})
                    stop_reason = "timeout"
                    message_id = await persist_assistant()
                    if message_id:
                        yield sse_event("message", {"id": message_id})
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
                        run_id=task_id,
                        checkpointer=request.app.state.checkpointer,
                        preferences=preferences,
                        history_summary=history_plan.summary,
                        observer=observer,
                        memories=memory_items,
                        memory_used=memory_used,
                        memory_enabled=memory_enabled,
                        memory_store=memory_store,
                        memory_provider=memory_provider,
                        handoffs=HandoffStore(request.app.state.pool),
                        conversation_id=conversation_id or "",
                        skill=skill,
                    ):
                        if await request.is_disconnected():
                            client_disconnected = True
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
                        elif name == "handoff":
                            # 图已在 await_handoff 中断，停止原因由图状态决定，不依赖 done 帧。
                            handoff_pending = bool(payload.get("id"))
                        elif name == "error":
                            run_error = {
                                "code": str(payload.get("code") or "agent_failed"),
                                "message": str(payload.get("message") or ""),
                            }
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
                run_error = {
                    "code": "agent_failed",
                    "message": "AI 助手处理失败，请稍后重试。",
                }
            if handoff_pending and not stop_reason:
                # 中断挂起时没有 done 帧，这里补稳定停止原因供任务与观测归类。
                stop_reason = "handoff_pending"
            message_id = await persist_assistant()
            if message_id:
                yield sse_event("message", {"id": message_id})
            yield "data: [DONE]\n\n"
        finally:
            # 客户端提前断开时会跳过 DONE，仍在生成器关闭前尽力保存已生成内容。
            await persist_assistant()
            if client_disconnected and not stop_reason:
                stop_reason = "client_disconnected"
            run_status, run_stop_reason = classify_run_outcome(
                stop_reason,
                pending_confirmation=pending_confirmation,
                handoff_pending=handoff_pending,
                error=run_error,
            )
            observer.set_output(
                assistant_text,
                sources=collected_sources,
                warning=collected_warning,
            )
            await persist_observer(
                request.app.state.pool,
                observer,
                run_status,
                run_stop_reason,
                run_error,
            )
            if user_id and getattr(request.app.state, "pool", None):
                # 任务收尾放在 finally，正常结束、超时与客户端断开都会记录终态。
                task_stop_reason = stop_reason or (
                    "completed"
                    if run_stop_reason in {"completed", "confirmation_pending"}
                    else run_stop_reason
                )
                await finish_task(
                    request.app.state.pool,
                    task_id,
                    task_stop_reason,
                    # 等待人工确认或人工处理时任务不结束，恢复后再落最终状态。
                    "waiting_confirmation"
                    if pending_confirmation and not stop_reason and not handoff_pending
                    else "waiting_human"
                    if handoff_pending
                    else "",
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
    user: dict[str, Any],
    *,
    source: str = "chat",
    client: str = "",
) -> dict:
    """未带检查点的旧凭证仍按原逻辑直接创建，保持接口向后兼容。"""
    started = time.perf_counter()
    # 旧凭证同样带上幂等键，升级后重试不会重复建单。
    payload = {
        key: value
        for key, value in dict(pending.payload).items()
        if not key.startswith("_")
    }
    if getattr(pending, "idempotency_key", ""):
        if pending.tool_name == "create_purchase_request_draft":
            payload["idempotencyKey"] = pending.idempotency_key
    try:
        if pending.tool_name == "decide_purchase_request":
            request_id = str(payload.get("requestId") or "")
            action = str(payload.get("action") or "approve")
            if not request_id:
                raise BusinessError("invalid_arguments", "审批确认缺少采购申请 ID", 422)
            created = await business.post(
                f"/purchase-requests/{request_id}/{'approve' if action == 'approve' else 'reject'}",
                authorization,
                {"comment": payload.get("comment") or ""},
            )
        else:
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
        receipt = await _mark_legacy_receipt(
            request,
            pending,
            user,
            "unknown" if unknown else "failed",
            error={"code": error.code, "message": error.message},
        )
        forbidden = error.code in {"forbidden", "unauthorized"} or error.status_code == 403
        await _record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=not forbidden,
            result_status="forbidden" if forbidden else ("unknown" if unknown else "failed"),
            confirmation_status="confirmed",
            deny_reason="forbidden" if forbidden else "",
            error={"code": error.code, "message": error.message},
            receipt=receipt,
            source=source,
            client=client,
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
        receipt = await _mark_legacy_receipt(
            request,
            pending,
            user,
            "unknown",
            error={"code": "write_unknown", "message": "确认创建结果未知"},
        )
        await _record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=True,
            result_status="unknown",
            confirmation_status="confirmed",
            error={"code": "write_unknown", "message": "确认创建结果未知"},
            receipt=receipt,
            source=source,
            client=client,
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
    receipt = await _mark_legacy_receipt(request, pending, user, "succeeded", result=created)
    await _record_confirmation_audit(
        request,
        pending,
        user,
        action="confirm_write",
        allowed=True,
        result_status="succeeded",
        confirmation_status="confirmed",
        result=created,
        receipt=receipt,
        source=source,
        client=client,
    )
    return {"ok": True, "data": {"request": created}, "error": None}


async def execute_confirmed_write(
    request: Request,
    pending: Any,
    authorization: str,
    business: BusinessAPI,
    user: dict[str, Any],
    *,
    source: str = "chat",
    client: str = "",
) -> dict:
    """网页与 MCP 共用确认写入执行链路，只改变审计来源，不复制业务写入逻辑。"""
    return await _legacy_confirm(
        request,
        pending,
        authorization,
        business,
        user,
        source=source,
        client=client,
    )


async def _mark_legacy_receipt(
    request: Request,
    pending: Any,
    user: dict[str, Any],
    status: str,
    *,
    result: Any = None,
    error: Any = None,
) -> dict[str, Any] | None:
    """旧凭证直接创建路径同样回写确认回执，保证管理员工作台可见。"""
    store: ToolReceiptStore = request.app.state.receipt_store
    try:
        return await store.mark_decision(
            idempotency_key=getattr(pending, "idempotency_key", ""),
            status=status,
            confirmed_by=str(user.get("id") or ""),
            confirmed_by_name=str(user.get("displayName") or user.get("name") or ""),
            confirmed_role=str(user.get("role") or ""),
            result=result,
            error=error,
            result_ref=str((result or {}).get("requestNo") or "")
            if isinstance(result, dict)
            else "",
        )
    except Exception:
        logger.warning("旧确认路径回执更新失败：trace_id=%s", pending.trace_id, exc_info=True)
        return None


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
    observer = RunObserver(
        str(pending.trace_id),
        thread_id=pending.thread_id,
        user_id=str((user or {}).get("id") or ""),
        title="",
        prompt_version=f"{SYSTEM_PROMPT_SPEC.label},{TOOL_PROMPT_SPEC.label}",
        metadata={
            "resumed_decision": decision,
            "confirmation_tool": pending.tool_name,
        },
    )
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
        observer=observer,
        audits=getattr(request.app.state, "audit_store", None) or get_audit_store(),
    )
    graph = build_agent_graph(
        request.app.state.checkpointer or MemorySaver(),
        settings,
    )
    run_status = "failed"
    run_stop_reason = "resume_failed"
    run_error: dict[str, Any] | None = None
    try:
        values = await resume_graph(
            graph,
            graph_config(pending.thread_id, runtime),
            {"decision": decision},
            settings.agent_timeout_seconds,
        )
        if values is None:
            run_stop_reason = "checkpoint_missing"
            return None
        confirmation_status = str(values.get("confirmation_status") or "")
        error = values.get("confirmation_error") or {}
        if confirmation_status == "confirmed":
            run_status, run_stop_reason = "completed", "completed"
        elif confirmation_status == "cancelled":
            run_status, run_stop_reason = "stopped", "cancelled"
        elif confirmation_status == "unknown":
            run_status = "failed"
            run_stop_reason = str(error.get("code") or "write_unknown")
            run_error = error if isinstance(error, dict) else {"code": run_stop_reason}
        elif confirmation_status in {"failed", "expired"}:
            run_status = "failed"
            run_stop_reason = str(
                error.get("code") or values.get("stop_reason") or confirmation_status
            )
            run_error = error if isinstance(error, dict) else {"code": run_stop_reason}
        else:
            run_status = "failed"
            run_stop_reason = str(values.get("stop_reason") or "confirmation_expired")
        return values
    except TimeoutError:
        run_status = "failed"
        run_stop_reason = "write_unknown" if decision == "approved" else "timeout"
        run_error = {"code": run_stop_reason, "message": "确认或取消恢复图超时"}
        raise
    except Exception as error:
        run_status = "failed"
        run_stop_reason = "resume_failed"
        run_error = {"type": type(error).__name__, "message": str(error)[:500]}
        raise
    finally:
        await persist_observer(
            request.app.state.pool,
            observer,
            run_status,
            run_stop_reason,
            run_error,
        )


@router.post("/confirm")
async def confirm(body: ConfirmRequest, request: Request) -> dict:
    """用户确认后恢复 LangGraph，由确认节点真正调用业务接口创建申请。"""
    settings = request.app.state.settings
    authorization = request.headers.get("authorization", "")
    if not body.confirmed:
        _, pending_for_audit = await request.app.state.confirmations.inspect(
            body.token, authorization
        )
        await _record_confirmation_audit(
            request,
            pending_for_audit,
            await _optional_actor(request),
            action="confirm_write",
            allowed=False,
            result_status="confirmation_required",
            confirmation_status="declined",
            deny_reason="confirmation_required",
            error={
                "code": "confirmation_required",
                "message": "用户未确认写入，未执行操作",
            },
            tool_name="write_confirmation",
        )
        return failure("confirmation_required", "请先在确认卡片上确认创建。")
    token_status, pending = await request.app.state.confirmations.consume(
        body.token, authorization
    )
    if token_status == "forbidden":
        _, pending_for_audit = await request.app.state.confirmations.inspect(
            body.token, authorization
        )
        await _record_confirmation_audit(
            request,
            pending_for_audit,
            await _optional_actor(request),
            action="confirm_write",
            allowed=False,
            result_status="forbidden",
            confirmation_status="declined",
            deny_reason="confirmation_forbidden",
            error={
                "code": "confirmation_forbidden",
                "message": "确认凭证与当前登录账号不匹配",
            },
            tool_name="write_confirmation",
        )
        return failure("confirmation_forbidden", "确认凭证与当前登录账号不匹配，请重新生成草案。")
    if token_status == "expired" or pending is None:
        _, pending_for_audit = await request.app.state.confirmations.inspect(
            body.token, authorization
        )
        await _record_confirmation_audit(
            request,
            pending_for_audit,
            await _optional_actor(request),
            action="confirm_write",
            allowed=False,
            result_status="expired",
            confirmation_status="expired",
            deny_reason="confirmation_expired",
            error={
                "code": "confirmation_expired",
                "message": "确认凭证不存在、已使用或已过期",
            },
            tool_name="write_confirmation",
        )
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
        await _record_confirmation_audit(
            request,
            pending,
            {},
            action="confirm_write",
            allowed=False,
            result_status="unauthorized",
            confirmation_status="declined",
            deny_reason="unauthorized",
            error={"code": error.code, "message": message},
        )
        return failure("confirmation_forbidden", message)
    required_permission = _confirmation_permission(pending)
    if required_permission not in permissions_for_user(user):
        receipt = await _mark_legacy_receipt(
            request,
            pending,
            user,
            "failed",
            error={"code": "forbidden_tool", "message": "当前账号无权执行该确认操作"},
        )
        await _record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=False,
            result_status="forbidden",
            confirmation_status="confirmed",
            deny_reason="forbidden_tool",
            error={"code": "forbidden_tool", "message": "当前账号无权执行该确认操作"},
            receipt=receipt,
        )
        return failure("forbidden_tool", "当前账号无权执行该确认操作。")
    if not get_tool_settings_store().is_enabled(pending.tool_name):
        receipt = await _mark_legacy_receipt(
            request,
            pending,
            user,
            "failed",
            error={"code": "tool_disabled", "message": "工具已被管理员停用"},
        )
        await _record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=False,
            result_status="disabled",
            confirmation_status="confirmed",
            deny_reason="tool_disabled",
            error={"code": "tool_disabled", "message": "工具已被管理员停用"},
            receipt=receipt,
        )
        return failure("tool_disabled", "该工具已被管理员停用，请稍后再试。")

    # 旧版本签发的凭证没有 thread_id，继续走原来的直接创建路径。
    if not pending.thread_id:
        return await _legacy_confirm(request, pending, authorization, business, user)
    try:
        values = await _resume_pending(
            request, pending, authorization, user, business, "approved"
        )
    except TimeoutError:
        receipt = await request.app.state.receipt_store.find_by_idempotency_key(
            pending.idempotency_key
        )
        await _record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=True,
            result_status="unknown",
            confirmation_status="confirmed",
            error={"code": "write_unknown", "message": "确认创建超时，结果未知"},
            receipt=receipt,
        )
        return failure(
            "write_unknown",
            "确认创建超时，结果未知。请到采购申请列表核对，不要重复提交。",
        )
    except Exception:
        logger.exception("LangGraph 确认恢复失败：trace_id=%s", pending.trace_id)
        receipt = await request.app.state.receipt_store.find_by_idempotency_key(
            pending.idempotency_key
        )
        await _record_confirmation_audit(
            request,
            pending,
            user,
            action="confirm_write",
            allowed=True,
            result_status="unknown",
            confirmation_status="confirmed",
            error={"code": "write_unknown", "message": "确认创建结果未知"},
            receipt=receipt,
        )
        return failure(
            "write_unknown",
            "确认创建结果未知，请到采购申请列表核对，不要重复提交。",
        )
    # 检查点不存在时仍按旧凭证创建，兼容升级前正在等待确认的会话。
    if values is None:
        return await _legacy_confirm(request, pending, authorization, business, user)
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


def _confirmation_permission(pending: Any) -> str:
    """按确认凭证类型和审批动作解析二次校验所需权限。"""
    if pending.tool_name == "decide_purchase_request":
        action = str((pending.payload or {}).get("action") or "approve")
        return APPROVAL_APPROVE if action == "approve" else APPROVAL_REJECT
    return PURCHASE_REQUEST_CREATE


@router.post("/cancel")
async def cancel(body: CancelRequest, request: Request) -> dict:
    """取消待确认写入：消费 token 并恢复暂停的图，不触碰业务表。"""
    authorization = request.headers.get("authorization", "")
    token_status, pending = await request.app.state.confirmations.consume(
        body.token, authorization
    )
    if token_status == "forbidden":
        _, pending_for_audit = await request.app.state.confirmations.inspect(
            body.token, authorization
        )
        await _record_confirmation_audit(
            request,
            pending_for_audit,
            await _optional_actor(request),
            action="cancel_write",
            allowed=False,
            result_status="forbidden",
            confirmation_status="declined",
            deny_reason="confirmation_forbidden",
            error={
                "code": "confirmation_forbidden",
                "message": "确认凭证与当前登录账号不匹配",
            },
            tool_name="write_confirmation",
        )
        return failure("confirmation_forbidden", "确认凭证与当前登录账号不匹配。")
    if token_status == "expired" or pending is None:
        _, pending_for_audit = await request.app.state.confirmations.inspect(
            body.token, authorization
        )
        await _record_confirmation_audit(
            request,
            pending_for_audit,
            await _optional_actor(request),
            action="cancel_write",
            allowed=False,
            result_status="expired",
            confirmation_status="expired",
            deny_reason="confirmation_expired",
            error={"code": "confirmation_expired", "message": "确认凭证不存在或已失效"},
            tool_name="write_confirmation",
        )
        return failure("confirmation_expired", "确认凭证不存在、已使用或已过期。")
    # 取消也要留下确认人审计；会话失效时仍允许取消，只是不记录姓名。
    user: dict[str, Any] = {}
    try:
        business_for_user = BusinessAPI(
            request.app.state.http, request.app.state.settings.api_base_url
        )
        user = await business_for_user.session(authorization)
    except BusinessError:
        user = {}
    resumed = False
    if pending.thread_id:
        business = BusinessAPI(
            request.app.state.http, request.app.state.settings.api_base_url
        )
        try:
            await _resume_pending(request, pending, authorization, user, business, "cancelled")
            resumed = True
        except Exception:
            # 取消不写业务表，图恢复失败也不能让用户继续持有已消费的 token。
            logger.warning("取消确认时恢复图失败：trace_id=%s", pending.trace_id, exc_info=True)
        # 取消后关闭本轮任务，避免一直停在等待确认状态。
        await close_thread_task(request.app.state.pool, pending.thread_id, "cancelled")
    receipt = await _mark_legacy_receipt(request, pending, user, "cancelled")
    if not resumed:
        await _record_confirmation_audit(
            request,
            pending,
            user,
            action="cancel_write",
            allowed=False,
            result_status="cancelled",
            confirmation_status="cancelled",
            deny_reason="cancelled_by_user",
            error={"code": "cancelled_by_user", "message": "用户取消写入，未执行"},
            receipt=receipt,
        )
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


def _tool_catalog_item(spec: Any, enabled: bool) -> dict[str, Any]:
    """把工具定义转换为管理员目录契约，参数 schema 与模型调用保持一致。"""
    schema = openai_schema(spec)
    return {
        "name": spec.name,
        "display": spec.display or spec.name,
        "description": spec.description,
        "params_schema": schema["function"]["parameters"],
        "read_only": spec.read_only,
        "write_type": "read" if spec.read_only else "write",
        "confirm_required": spec.confirm_required,
        "required_permissions": sorted(spec.required_permissions),
        "data_scope": spec.data_scope,
        "source_scope": spec.source_scope,
        "enabled": enabled,
        "governance": spec.governance(),
    }


@router.get("/tools")
async def tool_catalog(request: Request) -> dict:
    """管理员工具清单：参数、读写类型、权限、治理策略与启用状态。"""
    await _admin_user(request)
    settings = request.app.state.settings
    store = get_tool_settings_store()
    registry = build_registry(HANDLERS, settings.tool_timeout_seconds)
    items = [
        _tool_catalog_item(spec, store.is_enabled(spec.name))
        for spec in sorted(registry.values(), key=lambda item: item.name)
    ]
    return {"items": items, "total": len(items)}


@router.get("/audit-logs/options")
async def tool_audit_options(request: Request) -> dict:
    """管理员审计筛选项：部门、结果状态与全部已注册工具。"""
    await _admin_user(request)
    settings = request.app.state.settings
    registry = build_registry(HANDLERS, settings.tool_timeout_seconds)
    store: ToolAuditStore = getattr(request.app.state, "audit_store", None) or get_audit_store()
    try:
        options = await store.options()
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 审计数据库不可用") from error
    return {
        **options,
        "tools": [
            {"name": spec.name, "display": spec.display or spec.name}
            for spec in sorted(registry.values(), key=lambda item: item.name)
        ],
    }


@router.get("/audit-logs")
async def tool_audit_logs(
    request: Request,
    user_id: str = Query(default="", max_length=64),
    department: str = Query(default="", max_length=128),
    tool_name: str = Query(default="", max_length=64),
    result_status: str = Query(default="", max_length=64),
    allowed: str = Query(default="", max_length=8),
    read_write: str = Query(default="", max_length=16),
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=10000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """管理员分页查询全量工具审计，支持时间、人员、部门、工具与结果筛选。"""
    await _admin_user(request)
    allowed_value: bool | None
    if allowed in ("", "all"):
        allowed_value = None
    elif allowed in ("true", "1", "allowed"):
        allowed_value = True
    elif allowed in ("false", "0", "denied"):
        allowed_value = False
    else:
        raise HTTPException(422, "allowed 只支持 true 或 false")
    if read_write and read_write not in {"read", "write"}:
        raise HTTPException(422, "read_write 只支持 read 或 write")
    start, end = _normalized_time_range(from_, to, 30)
    store: ToolAuditStore = getattr(request.app.state, "audit_store", None) or get_audit_store()
    try:
        return await store.list(
            user_id=user_id.strip(),
            department=department.strip(),
            tool_name=tool_name.strip(),
            result_status=result_status.strip(),
            allowed=allowed_value,
            read_write=read_write,
            start=start,
            end=end,
            page=page,
            page_size=page_size,
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 审计数据库不可用") from error


@router.get("/audit-logs/{audit_id}")
async def tool_audit_log_detail(audit_id: str, request: Request) -> dict:
    """管理员查看单条审计详情，包括脱敏参数、结果、确认人与运行关联。"""
    await _admin_user(request)
    store: ToolAuditStore = getattr(request.app.state, "audit_store", None) or get_audit_store()
    try:
        item = await store.get(audit_id)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 审计数据库不可用") from error
    if item is None:
        raise HTTPException(404, "审计记录不存在")
    return {"item": item}


@router.put("/tools/{name}")
async def update_tool(name: str, body: ToolToggleRequest, request: Request) -> dict:
    """管理员启用或停用工具；停用后下一轮请求不再向模型公开。"""
    user = await _admin_user(request)
    settings = request.app.state.settings
    registry = build_registry(HANDLERS, settings.tool_timeout_seconds)
    spec = registry.get(name)
    if spec is None:
        raise HTTPException(404, f"工具『{name}』不存在")
    try:
        await get_tool_settings_store().set_enabled(
            name,
            body.enabled,
            str(user.get("id") or ""),
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 工具开关数据库不可用") from error
    return {"item": _tool_catalog_item(spec, body.enabled)}


@router.get("/tool-receipts")
async def list_tool_receipts(
    request: Request,
    status: str = Query(default="", max_length=32),
    tool_name: str = Query(default="", max_length=64),
    user_id: str = Query(default="", max_length=64),
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=10000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """管理员分页查询写操作确认回执，支持状态、工具、用户和时间筛选。"""
    await _admin_user(request)
    if status and status not in {
        "pending_confirmation",
        "succeeded",
        "failed",
        "unknown",
        "cancelled",
        "expired",
    }:
        raise HTTPException(422, f"不支持的回执状态：{status}")
    start, end = _normalized_time_range(from_, to, 7)
    store: ToolReceiptStore = request.app.state.receipt_store
    try:
        return await store.list(
            status=status,
            tool_name=tool_name,
            user_id=user_id,
            start=start,
            end=end,
            page=page,
            page_size=page_size,
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 回执数据库不可用") from error


@router.get("/tool-receipts/{receipt_id}")
async def tool_receipt_detail(receipt_id: str, request: Request) -> dict:
    """管理员查看单条回执的参数、预览、三态结果与确认审计。"""
    await _admin_user(request)
    store: ToolReceiptStore = request.app.state.receipt_store
    try:
        item = await store.get(receipt_id)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 回执数据库不可用") from error
    if item is None:
        raise HTTPException(404, "回执不存在")
    return {"item": item}


@router.post("/tool-receipts/{receipt_id}/resolve")
async def resolve_tool_receipt(
    receipt_id: str, body: ReceiptResolveRequest, request: Request
) -> dict:
    """对结果未知回执做人工确认或标记失败，二选一处置并记录管理员。"""
    user = await _admin_user(request)
    store: ToolReceiptStore = request.app.state.receipt_store
    try:
        outcome, item = await store.resolve_unknown(
            receipt_id=receipt_id,
            resolution=body.resolution,
            note=body.note.strip(),
            admin_id=str(user.get("id") or ""),
            admin_name=str(user.get("displayName") or user.get("name") or ""),
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 回执数据库不可用") from error
    if outcome == "missing":
        raise HTTPException(404, "回执不存在")
    if outcome == "conflict":
        raise HTTPException(409, "只有结果未知的回执可以人工处置")
    return {"item": item}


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


@router.get("/feedback/mine")
async def my_feedback(
    request: Request,
    thread_id: str = Query(default="", max_length=160),
) -> dict:
    """返回当前用户自己的反馈，用于聊天历史恢复后回显点赞与点踩状态。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    user_id = str(user.get("id") or "")
    if not user_id:
        raise HTTPException(401, "登录状态已失效，请重新登录")
    try:
        items = await ObservabilityStore(request.app.state.pool).list_my_feedback(
            user_id, thread_id
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 反馈数据库暂不可用") from error
    return {"items": items}


@router.post("/feedback")
async def save_feedback(body: FeedbackRequest, request: Request) -> dict:
    """新增或修改当前用户对助手消息的反馈，重复提交保持幂等。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    user_id = str(user.get("id") or "")
    if not user_id:
        raise HTTPException(401, "登录状态已失效，请重新登录")
    if body.rating == -1 and not body.reasons:
        raise HTTPException(422, "点踩至少选择一个原因")
    if body.rating == 1 and body.reasons:
        raise HTTPException(422, "点赞不需要选择点踩原因")
    payload = body.model_dump()
    payload["comment"] = body.comment.strip()
    try:
        item = await ObservabilityStore(request.app.state.pool).upsert_feedback(
            user_id, payload
        )
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 反馈数据库暂不可用") from error
    return {"item": item}


@router.delete("/feedback")
async def revoke_feedback(
    request: Request,
    message_id: str = Query(min_length=1, max_length=160),
) -> dict:
    """撤销当前用户对指定助手消息的反馈，其他用户记录不受影响。"""
    user = await _login_user(request, request.headers.get("authorization", ""))
    user_id = str(user.get("id") or "")
    if not user_id:
        raise HTTPException(401, "登录状态已失效，请重新登录")
    try:
        deleted = await ObservabilityStore(request.app.state.pool).delete_feedback(
            user_id, message_id
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 反馈数据库暂不可用") from error
    return {"deleted": deleted}


@router.get("/observability/summary")
async def observability_summary(
    request: Request,
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    days: int = Query(default=7, ge=1, le=90),
) -> dict:
    """管理员查看时间范围内的运行、模型、工具与反馈聚合指标。"""
    await _admin_user(request)
    start, end = _normalized_time_range(from_time, to_time, days)
    try:
        return await ObservabilityStore(request.app.state.pool).summary(start, end)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 观测数据库暂不可用，请检查初始化脚本") from error


@router.get("/observability/runs")
async def observability_runs(
    request: Request,
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    days: int = Query(default=7, ge=1, le=90),
    status: str = Query(default="", max_length=64),
    stop_reason: str = Query(default="", max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """管理员按状态、日期与停止原因分页查看近期运行。"""
    await _admin_user(request)
    start, end = _normalized_time_range(from_time, to_time, days)
    try:
        return await ObservabilityStore(request.app.state.pool).list_runs(
            start=start,
            end=end,
            status=status.strip(),
            stop_reason=stop_reason.strip(),
            page=page,
            page_size=page_size,
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 观测数据库暂不可用，请检查初始化脚本") from error


@router.get("/observability/runs/{run_id}")
async def observability_run_detail(run_id: str, request: Request) -> dict:
    """管理员查看单次运行的消息摘要、合并时间线、错误与关联反馈。"""
    await _admin_user(request)
    try:
        detail = await ObservabilityStore(request.app.state.pool).run_detail(run_id)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 观测数据库暂不可用，请检查初始化脚本") from error
    if detail is None:
        raise HTTPException(404, "运行记录不存在")
    return detail


@router.get("/observability/bad-cases")
async def observability_bad_cases(
    request: Request,
    target: str = Query(default="", max_length=16),
    ids: str = Query(default="", max_length=8000),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict:
    """管理员查看 Bad Case 候选，可按 agent/rag 与候选 ID 过滤。"""
    await _admin_user(request)
    if target and target not in {"agent", "rag"}:
        raise HTTPException(422, "Bad Case 目标必须是 agent 或 rag")
    parsed_ids = [item.strip() for item in ids.split(",") if item.strip()] if ids else None
    try:
        items = await ObservabilityStore(request.app.state.pool).list_bad_cases(
            target=target,
            ids=parsed_ids,
            limit=limit,
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 观测数据库暂不可用，请检查初始化脚本") from error
    return {"items": items}


@router.post("/observability/bad-cases")
async def mark_observability_bad_case(
    body: BadCaseRequest, request: Request
) -> dict:
    """管理员把运行标记为 Bad Case，供后续补齐标注与导出评测候选。"""
    user = await _admin_user(request)
    actor_id = str(user.get("id") or "")
    try:
        item = await ObservabilityStore(request.app.state.pool).mark_bad_case(
            str(body.run_id),
            actor_id,
            body.model_dump(),
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 观测数据库暂不可用，请检查初始化脚本") from error
    if item is None:
        raise HTTPException(404, "运行记录不存在")
    return {"item": item}


@router.delete("/observability/bad-cases/{case_id}")
async def delete_observability_bad_case(case_id: str, request: Request) -> dict:
    """管理员取消 Bad Case 标记，不删除原运行或用户反馈。"""
    await _admin_user(request)
    try:
        deleted = await ObservabilityStore(request.app.state.pool).delete_bad_case(
            case_id
        )
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 观测数据库暂不可用，请检查初始化脚本") from error
    if not deleted:
        raise HTTPException(404, "Bad Case 候选不存在")
    return {"deleted": True}


@router.get("/observability/bad-cases/export.yaml")
async def export_observability_bad_cases(
    request: Request,
    target: str = Query(default="agent", pattern=r"^(agent|rag)$"),
    ids: str = Query(default="", max_length=8000),
) -> Response:
    """下载与正式评测文件风格一致的 Bad Case 候选 YAML，不修改基准集。"""
    await _admin_user(request)
    parsed_ids = [item.strip() for item in ids.split(",") if item.strip()] if ids else None
    try:
        items = await ObservabilityStore(request.app.state.pool).list_bad_cases(
            target=target,
            ids=parsed_ids,
            limit=500,
        )
        content = build_bad_case_export_yaml(items, target)
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 观测数据库暂不可用，请检查初始化脚本") from error
    filename = f"bad-cases-{target}-{datetime.now(UTC).strftime('%Y%m%d')}.yaml"
    return Response(
        content=content.encode("utf-8"),
        media_type="application/x-yaml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/documents", response_model=DocumentResponse, status_code=201)
async def upload_document(
    request: Request,
    file: UploadFile = File(description="UTF-8 文本或含文字层的 PDF"),
    chunk_size: int | None = Form(default=None, ge=50, le=10000),
    overlap: int | None = Form(default=None, ge=0, le=9999),
    version: str | None = Form(default=None, max_length=64),
    effective_from: str | None = Form(default=None, max_length=32),
) -> dict:
    """兼容旧上传入口：管理员上传后直接发布，既有调用行为保持不变。"""
    user = await _knowledge_user(request, manage=True)
    settings = request.app.state.settings
    size = chunk_size if chunk_size is not None else settings.chunk_size
    shared = overlap if overlap is not None else settings.chunk_overlap
    try:
        if shared >= size:
            raise ValueError("overlap 必须小于 chunk_size")
        # 上传权限在任何文件读取或模型调用之前校验，避免未授权调用消耗资源。
        data = await file.read(settings.max_upload_bytes + 1)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(413, "上传文件超出大小限制")
        effective = (effective_from or "").strip()
        meta = {
            "version": (version or "").strip(),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        filename = Path((file.filename or "document.txt").replace("\\", "/")).name
        text = await run_in_threadpool(extract_text, filename, data)
        # 兼容旧上传接口：沿用 413 语义，避免超大文本在切块前消耗过多内存。
        if len(text) > size + (MAX_CHUNKS - 1) * (size - shared):
            raise HTTPException(413, "片段数超过 2000，请拆分文件或增大 chunk_size")
        provider = create_embedding(settings, request.app.state.http)
        created = await create_document(
            request.app.state.pool,
            provider,
            filename=filename,
            content_type=file.content_type or "application/octet-stream",
            content=text,
            actor=actor_from_user(user),
            chunk_size=size,
            overlap=shared,
            meta=meta,
            effective_from=effective or None,
            legacy_version=(version or "").strip(),
            initial_status="published",
        )
        return {
            "id": created["id"],
            "filename": created["filename"],
            "chunk_count": created["chunk_count"],
            "embedding_provider": created["embedding_provider"],
        }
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
    """显式调试检索接口，与聊天共用同一套召回阶段文档权限过滤。"""
    if not body.query.strip():
        raise HTTPException(422, "query 不能为空白")
    user = await _optional_session_user(request)
    access = access_context_for_user(user)
    try:
        provider = create_embedding(request.app.state.settings, request.app.state.http)
        return await search_documents(
            request.app.state.pool,
            provider,
            body.query,
            body.top_k,
            access=access,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.get("/knowledge/documents")
async def knowledge_document_list(
    request: Request,
    keyword: str = Query(default="", max_length=200),
    status: str = Query(default="", max_length=32),
    department: str = Query(default="", max_length=128),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """知识库管理列表：按关键字、生命周期状态和部门筛选并分页。"""
    await _knowledge_user(request)
    try:
        return await list_documents(
            request.app.state.pool,
            keyword=keyword,
            status=status,
            department=department,
            page=page,
            page_size=page_size,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/knowledge/documents", status_code=201)
async def knowledge_document_create(request: Request) -> dict:
    """上传或新建草稿文档，支持 multipart 文件和 JSON 正文两种请求。"""
    user = await _knowledge_user(request, manage=True)
    settings = request.app.state.settings
    try:
        payload = await _knowledge_create_payload(request)
        chunk_size = payload.get("chunk_size") or settings.chunk_size
        overlap = (
            payload.get("overlap")
            if payload.get("overlap") is not None
            else settings.chunk_overlap
        )
        provider = create_embedding(settings, request.app.state.http)
        return await create_document(
            request.app.state.pool,
            provider,
            filename=payload["filename"],
            content_type=payload["content_type"],
            content=payload["content"],
            actor=actor_from_user(user),
            chunk_size=chunk_size,
            overlap=overlap,
            meta=payload.get("meta") or {},
            department=payload.get("department") or "",
            visibility_scope=payload.get("visibility_scope") or "all",
            visibility_roles=payload.get("visibility_roles") or [],
            visibility_departments=payload.get("visibility_departments") or [],
            effective_from=payload.get("effective_from"),
            expires_at=payload.get("expires_at"),
            legacy_version=payload.get("legacy_version") or "",
            initial_status="draft",
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.get("/knowledge/documents/{document_id}")
async def knowledge_document_detail(document_id: str, request: Request) -> dict:
    """返回文档元数据、当前正文、版本历史、切块预览与审计事件。"""
    await _knowledge_user(request)
    try:
        return await get_document_detail(request.app.state.pool, document_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.put("/knowledge/documents/{document_id}")
async def knowledge_document_update(document_id: str, request: Request) -> dict:
    """编辑文档并生成新版本；支持上传替换文件或 JSON 元数据/正文修改。"""
    user = await _knowledge_user(request, manage=True)
    settings = request.app.state.settings
    try:
        payload = await _knowledge_update_payload(request)
        provider = create_embedding(settings, request.app.state.http)
        kwargs: dict[str, Any] = {
            "filename": payload["filename"] if "filename" in payload else None,
            "content_type": payload["content_type"] if "content_type" in payload else None,
            "content": payload["content"] if "content" in payload else None,
            "chunk_size": payload["chunk_size"] if "chunk_size" in payload else None,
            "overlap": payload["overlap"] if "overlap" in payload else None,
            "meta": payload["meta"] if "meta" in payload else None,
            "department": payload["department"] if "department" in payload else None,
            "visibility_scope": (
                payload["visibility_scope"] if "visibility_scope" in payload else None
            ),
            "visibility_roles": (
                payload["visibility_roles"] if "visibility_roles" in payload else None
            ),
            "visibility_departments": (
                payload["visibility_departments"]
                if "visibility_departments" in payload
                else None
            ),
            "effective_from": payload["effective_from"] if "effective_from" in payload else UNSET,
            "expires_at": payload["expires_at"] if "expires_at" in payload else UNSET,
        }
        return await edit_document(
            request.app.state.pool,
            provider,
            document_id,
            actor=actor_from_user(user),
            **kwargs,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/knowledge/documents/{document_id}/submit")
async def knowledge_document_submit(document_id: str, request: Request) -> dict:
    """草稿提交审核，进入 pending_review。"""
    user = await _knowledge_user(request, manage=True)
    try:
        return await submit_document(
            request.app.state.pool,
            document_id,
            actor=actor_from_user(user),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/knowledge/documents/{document_id}/review")
async def knowledge_document_review(
    document_id: str,
    body: KnowledgeReviewRequest,
    request: Request,
) -> dict:
    """审核通过（待发布）或驳回回草稿，并记录审核人与时间。"""
    user = await _knowledge_user(request, manage=True)
    try:
        return await review_document(
            request.app.state.pool,
            document_id,
            decision=body.decision,
            comment=body.comment,
            actor=actor_from_user(user),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/knowledge/documents/{document_id}/publish")
async def knowledge_document_publish(document_id: str, request: Request) -> dict:
    """发布审核通过版本并记录发布人、发布时间。"""
    user = await _knowledge_user(request, manage=True)
    try:
        return await publish_document(
            request.app.state.pool,
            document_id,
            actor=actor_from_user(user),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/knowledge/documents/{document_id}/archive")
async def knowledge_document_archive(document_id: str, request: Request) -> dict:
    """归档文档并保留全部版本，归档后不再参与检索。"""
    user = await _knowledge_user(request, manage=True)
    try:
        return await archive_document(
            request.app.state.pool,
            document_id,
            actor=actor_from_user(user),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.get("/knowledge/documents/{document_id}/versions")
async def knowledge_document_versions(document_id: str, request: Request) -> dict:
    """返回文档全部历史版本摘要，按版本号倒序排列。"""
    await _knowledge_user(request)
    try:
        items = await list_document_versions(request.app.state.pool, document_id)
        return {"items": items}
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.get("/knowledge/documents/{document_id}/chunks")
async def knowledge_document_chunks(
    document_id: str,
    request: Request,
    version_no: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """分页返回指定版本切块预览，不包含向量数据。"""
    await _knowledge_user(request)
    try:
        return await list_document_chunks(
            request.app.state.pool,
            document_id,
            version_no=version_no,
            offset=offset,
            limit=limit,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/knowledge/documents/{document_id}/rollback")
async def knowledge_document_rollback(
    document_id: str,
    body: KnowledgeRollbackRequest,
    request: Request,
) -> dict:
    """回滚到指定版本并生成新的可追溯发布版本。"""
    user = await _knowledge_user(request, manage=True)
    try:
        return await rollback_document(
            request.app.state.pool,
            document_id,
            version_no=body.version_no,
            reason=body.reason,
            actor=actor_from_user(user),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/knowledge/documents/{document_id}/reindex")
async def knowledge_document_reindex(
    document_id: str,
    request: Request,
    body: KnowledgeReindexRequest | None = None,
) -> dict:
    """重新切分并重嵌入文档；相同参数与向量空间重复触发时幂等返回。"""
    user = await _knowledge_user(request, manage=True)
    settings = request.app.state.settings
    try:
        provider = create_embedding(settings, request.app.state.http)
        return await reindex_document(
            request.app.state.pool,
            provider,
            document_id,
            actor=actor_from_user(user),
            chunk_size=body.chunk_size if body else None,
            overlap=body.overlap if body else None,
            embedding_dim=settings.embedding_dim,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error
