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
) -> AsyncIterator[AgentEvent]:
    """按配置运行图；未传检查点时使用进程内 MemorySaver 供测试与评估。"""
    deadline = deadline or time.monotonic() + settings.agent_timeout_seconds
    run_id = str(uuid4())
    resolved_thread = thread_id or f"run:{run_id}"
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
    )
    graph = build_agent_graph(checkpointer or MemorySaver(), settings)
    config = graph_config(resolved_thread, runtime)
    initial: dict[str, Any] = {
        "run_id": run_id,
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
    except Exception:
        # 未预期异常只向客户端暴露稳定错误码，详细堆栈留在服务端日志。
        logger.exception("Agent 图执行失败：thread_id=%s", resolved_thread)
        yield event("error", code="agent_failed", message="AI 助手处理失败，请稍后重试。")
