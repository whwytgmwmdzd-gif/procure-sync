"""图运行时装配，复用手写 Agent 已有的工具与业务客户端。"""

import time
from typing import Any

import httpx
from psycopg_pool import AsyncConnectionPool

from app.agent.state import GraphRuntime
from app.config import Settings
from app.services.business_api import BusinessAPI
from app.services.confirmations import ConfirmationStore, PendingWrite
from app.services.embedding import HashEmbedding, create_embedding
from app.services.handoffs import HandoffStore
from app.services.memories import MemoryStore
from app.services.tool_audit import ToolAuditStore, get_audit_store
from app.services.tool_receipts import ToolReceiptStore, get_receipt_store
from app.skills.models import SkillTemplate
from app.tools.handlers import HANDLERS, ToolContext
from app.tools.permissions import permissions_for_user
from app.tools.registry import build_registry
from app.tools.runtime import ToolRuntime
from app.tools.settings import get_tool_settings_store


def build_graph_runtime(
    settings: Settings,
    http: httpx.AsyncClient | None,
    pool: AsyncConnectionPool | None,
    confirmations: ConfirmationStore,
    authorization: str,
    user: dict[str, Any] | None,
    *,
    business: Any = None,
    deadline: float | None = None,
    thread_id: str = "",
    pending_write: PendingWrite | None = None,
    observer: Any = None,
    receipts: ToolReceiptStore | None = None,
    audits: ToolAuditStore | None = None,
    memories: MemoryStore | None = None,
    memory_provider: Any = None,
    memory_enabled: bool = True,
    handoffs: HandoffStore | None = None,
    source: str = "chat",
    client: str = "",
    skill: SkillTemplate | None = None,
) -> GraphRuntime:
    """装配工具运行时；Authorization 只存在于本次运行内存中。"""
    # 有数据库时复用应用级回执仓库；无数据库的测试直接使用内存实现，避免复用已关闭连接池。
    receipt_store = receipts or (get_receipt_store() if pool is not None else ToolReceiptStore())
    audit_store = audits or (get_audit_store() if pool is not None else ToolAuditStore())
    tool_runtime = ToolRuntime(
        build_registry(
            HANDLERS,
            settings.tool_timeout_seconds,
            disabled=get_tool_settings_store().disabled(),
        ),
        confirmations,
        pool,  # type: ignore[arg-type]
        receipts=receipt_store,
        audits=audit_store,
    )
    # 权限由服务端会话推导；匿名访问得到空集，业务工具不会出现在模型上下文中。
    resolved_memories = memories or MemoryStore(
        pool,
        max_content_chars=settings.memory_max_content_chars,
        max_items=settings.memory_max_items,
    )
    if memory_provider is None:
        try:
            memory_provider = (
                create_embedding(settings, http)
                if http is not None
                else HashEmbedding(settings.embedding_dim)
            )
        except ValueError:
            # 向量配置残缺时工具仍可启动，但记忆写入会明确失败而不是静默降级。
            memory_provider = None
    tool_context = ToolContext(
        business or BusinessAPI(http, settings.api_base_url),  # type: ignore[arg-type]
        authorization,
        user_id=str((user or {}).get("id") or ""),
        role=str((user or {}).get("role") or ""),
        user_name=str((user or {}).get("displayName") or (user or {}).get("name") or ""),
        department=str((user or {}).get("department") or ""),
        permissions=permissions_for_user(user),
        thread_id=thread_id,
        source=source,
        client=client,
        memories=resolved_memories,
        memory_provider=memory_provider,
        memory_enabled=memory_enabled,
        # 技能白名单交给执行层二次校验，未选择技能时不限制工具。
        allowed_tools=frozenset(skill.allowed_tools) if skill is not None else None,
        skill_id=skill.id if skill is not None else "",
        skill_version=skill.version if skill is not None else "",
        skill_name=skill.name if skill is not None else "",
    )
    return GraphRuntime(
        settings=settings,
        http=http,
        business=tool_context.business,
        tool_runtime=tool_runtime,
        tool_context=tool_context,
        confirmations=confirmations,
        pool=pool,
        deadline=deadline or time.monotonic() + settings.agent_timeout_seconds,
        thread_id=thread_id,
        pending_write=pending_write,
        observer=observer,
        receipts=receipt_store,
        audits=audit_store,
        memories=resolved_memories,
        memory_provider=memory_provider,
        memory_enabled=memory_enabled,
        handoffs=handoffs or HandoffStore(pool),
        skill=skill,
    )
