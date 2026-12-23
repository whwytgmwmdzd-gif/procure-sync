"""Agent 服务门面：保留原 stream_agent 契约，内部交由 LangGraph 编排。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from psycopg_pool import AsyncConnectionPool

from app.agent.errors import AgentUpstreamError
from app.agent.events import AgentEvent, event
from app.agent.graph import build_agent_graph, graph_config, stream_graph
from app.agent.runtime import build_graph_runtime
from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.confirmations import ConfirmationStore
from app.services.handoffs import HandoffStore
from app.services.memories import MemoryStore
from app.skills.models import SkillTemplate

logger = logging.getLogger(__name__)

# 兼容旧模块的导入路径，路由与测试可继续从 services.agent 取得错误类型。
__all__ = ["AgentEvent", "AgentUpstreamError", "event", "stream_agent"]


async def stream_agent(
    settings: Settings,
    http: httpx.AsyncClient | None,
    pool: AsyncConnectionPool | None,
    confirmations: ConfirmationStore,
    messages: list[ChatMessage],
    hits: list[dict[str, Any]],
    authorization: str,
    business: Any = None,
    deadline: float | None = None,
    user: dict[str, Any] | None = None,
    thread_id: str | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    run_id: str | None = None,
    preferences: dict[str, Any] | None = None,
    history_summary: str = "",
    observer: Any = None,
    source: str = "chat",
    client: str = "",
    receipts: Any = None,
    audits: Any = None,
    memories: list[dict[str, Any]] | None = None,
    memory_used: bool = False,
    memory_enabled: bool = True,
    memory_store: MemoryStore | None = None,
    memory_provider: Any = None,
    handoffs: HandoffStore | None = None,
    conversation_id: str = "",
    skill: SkillTemplate | None = None,
) -> AsyncIterator[AgentEvent]:
    """按配置运行图；未传检查点时使用进程内 MemorySaver 供测试与评估。"""
    deadline = deadline or time.monotonic() + settings.agent_timeout_seconds
    # 任务号由路由层生成，便于对话结束后把结果回写到同一条任务记录。
    resolved_run_id = run_id or str(uuid4())
    resolved_thread = thread_id or f"run:{resolved_run_id}"
    runtime = build_graph_runtime(
        settings,
        http,
        pool,
        confirmations,
        authorization,
        user,
        business=business,
        deadline=deadline,
        thread_id=resolved_thread,
        observer=observer,
        source=source,
        client=client,
        receipts=receipts,
        audits=audits,
        memories=memory_store,
        memory_provider=memory_provider,
        memory_enabled=memory_enabled,
        handoffs=handoffs,
        skill=skill,
    )
    # 工具上下文需要本轮运行号，记忆和转人工记录据此溯源；该值不额外写入检查点。
    runtime.tool_context.run_id = resolved_run_id
    # 偏好属于本次请求的运行时附加信息，不写入检查点，也不进入工具权限判断。
    runtime.extras["preferences"] = preferences or {}
    # 较早轮次摘要由路由层压缩，只注入本轮提示词，不进入检查点。
    runtime.extras["history_summary"] = history_summary
    # 长期记忆由路由层按当前用户预取，节点只负责注入提示词，避免节点内二次查库。
    runtime.extras["memories"] = memories or []
    runtime.extras["memory_used"] = bool(memory_used)
    runtime.extras["memory_enabled"] = bool(memory_enabled)
    # 转人工记录需要绑定会话 UUID，便于人工回复后写回同一段历史。
    runtime.extras["conversation_id"] = conversation_id
    graph = build_agent_graph(checkpointer or MemorySaver(), settings)
    config = graph_config(resolved_thread, runtime)
    initial: dict[str, Any] = {
        "run_id": resolved_run_id,
        "input_messages": [message.model_dump() for message in messages],
        "hits": hits,
    }
    if not settings.llm_configured:
        # 保留旧版无 Key 提示，前端和评估脚本据此识别确定性演示模式。
        yield event(
            "warning",
            message="未配置 AI_LLM_API_KEY，已启用关键词演示 Agent，不会调用外部模型。",
        )
    timeout_notice = (
        f"本轮处理已达到 {settings.agent_timeout_seconds:.0f} 秒上限，"
        "请缩小问题范围后重试。"
    )
    try:
        async with asyncio.timeout(max(0.001, deadline - time.monotonic())):
            async for item in stream_graph(graph, initial, config):
                yield item
    except TimeoutError:
        yield event("token", content=timeout_notice)
        # 观测与任务收尾需要明确停止原因，避免外层把超时误判为正常完成。
        yield event(
            "done",
            stop_reason="timeout",
            tool_calls_used=0,
            model_calls=0,
            step_count=0,
        )
    except Exception:
        # 未预期异常只向客户端暴露稳定错误码，详细堆栈留在服务端日志。
        logger.exception("Agent 图执行失败：thread_id=%s", resolved_thread)
        yield event("error", code="agent_failed", message="AI 助手处理失败，请稍后重试。")
