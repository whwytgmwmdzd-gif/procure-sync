"""LangGraph 主编排：准备上下文 → 模型决策 → 工具 → 确认中断 → 恢复 → 回答。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import wraps
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agent.events import AgentEvent
from app.agent.nodes import (
    apply_confirmation,
    apply_handoff,
    await_confirmation,
    await_handoff,
    create_handoff,
    decide,
    execute_tools,
    finalize,
    prepare,
)
from app.agent.state import AgentState, GraphRuntime
from app.config import Settings

logger = logging.getLogger(__name__)


def _observed_node(name: str, node: Any) -> Any:
    """包装图节点，在不改变返回值的前提下记录节点级耗时与错误。"""

    @wraps(node)
    async def wrapped(state: AgentState, config: dict[str, Any]) -> Any:
        """执行原节点并在结束时把 span 放入本次运行观测器。"""
        runtime = (config.get("configurable") or {}).get("runtime")
        observer = getattr(runtime, "observer", None)
        if observer is None:
            return await node(state, config)
        started_at = datetime.now(UTC)
        started = time.perf_counter()
        status = "ok"
        error: dict[str, Any] | None = None
        try:
            return await node(state, config)
        except BaseException as exc:
            # LangGraph 的人工确认中断不是失败，其他异常保留类型与摘要用于排障。
            if "interrupt" in type(exc).__name__.lower():
                status = "interrupted"
            else:
                status = "error"
                error = {"type": type(exc).__name__, "message": str(exc)[:500]}
            raise
        finally:
            try:
                observer.add_span(
                    "node",
                    name,
                    started_at=started_at,
                    ended_at=datetime.now(UTC),
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    status=status,
                    error=error,
                    attributes={"phase": "graph"},
                )
            except Exception:
                logger.warning("节点观测采集失败：node=%s", name, exc_info=True)

    return wrapped


def _after_decide(state: AgentState) -> str:
    """模型要求调用工具时进入执行节点，否则直接收尾。"""
    return "tools" if state.get("pending_tool_calls") else "finalize"


def _after_prepare(state: AgentState) -> str:
    """用户明确要求转人工时跳过模型决策，先落地记录再挂起。"""
    return "create_handoff" if state.get("handoff_requested") else "decide"


def _after_tools(state: AgentState) -> str:
    """写入草案需要人工确认；达到上限则结束，其余情况回到模型。"""
    if state.get("handoff_requested"):
        return "create_handoff"
    if state.get("pending_confirmation"):
        return "await_confirmation"
    if state.get("limit_reached"):
        return "finalize"
    return "decide"


def _after_create_handoff(state: AgentState) -> str:
    """记录创建成功才进入 interrupt；创建失败直接收尾并给出提示。"""
    return "await_handoff" if state.get("handoff_id") else "finalize"


def build_agent_graph(
    checkpointer: BaseCheckpointSaver[Any],
    settings: Settings,
):
    """装配可持久化、可中断恢复的 Agent 状态图。"""
    workflow = StateGraph(AgentState)
    workflow.add_node("prepare", _observed_node("prepare", prepare))
    workflow.add_node("decide", _observed_node("decide", decide))
    workflow.add_node("tools", _observed_node("tools", execute_tools))
    workflow.add_node(
        "await_confirmation",
        _observed_node("await_confirmation", await_confirmation),
    )
    workflow.add_node(
        "apply_confirmation",
        _observed_node("apply_confirmation", apply_confirmation),
    )
    workflow.add_node("create_handoff", _observed_node("create_handoff", create_handoff))
    workflow.add_node("await_handoff", _observed_node("await_handoff", await_handoff))
    workflow.add_node("apply_handoff", _observed_node("apply_handoff", apply_handoff))
    workflow.add_node("finalize", _observed_node("finalize", finalize))

    workflow.add_edge(START, "prepare")
    workflow.add_conditional_edges(
        "prepare", _after_prepare, ["decide", "create_handoff"]
    )
    workflow.add_conditional_edges("decide", _after_decide, ["tools", "finalize"])
    workflow.add_conditional_edges(
        "tools",
        _after_tools,
        ["await_confirmation", "create_handoff", "finalize", "decide"],
    )
    workflow.add_edge("await_confirmation", "apply_confirmation")
    workflow.add_edge("apply_confirmation", "finalize")
    workflow.add_conditional_edges(
        "create_handoff", _after_create_handoff, ["await_handoff", "finalize"]
    )
    workflow.add_edge("await_handoff", "apply_handoff")
    workflow.add_edge("apply_handoff", "finalize")
    workflow.add_edge("finalize", END)
    return workflow.compile(
        checkpointer=checkpointer,
        name="procure-agent",
    )


def graph_config(thread_id: str, runtime: GraphRuntime) -> dict[str, Any]:
    """构造 LangGraph 配置；运行时对象不写进检查点。"""
    return {"configurable": {"thread_id": thread_id, "runtime": runtime}}


async def stream_graph(
    graph: Any,
    initial_state: AgentState,
    config: dict[str, Any],
) -> AsyncIterator[AgentEvent]:
    """把节点自定义事件转换为现有 SSE 事件二元组。"""
    async for chunk in graph.astream(initial_state, config, stream_mode="custom"):
        if isinstance(chunk, dict) and "event" in chunk:
            yield str(chunk["event"]), chunk.get("payload") or {}


async def resume_graph(
    graph: Any,
    config: dict[str, Any],
    decision: dict[str, Any],
    timeout_seconds: float,
) -> AgentState | None:
    """恢复被 interrupt 暂停的图，返回结束后可读状态。"""
    snapshot = await graph.aget_state(config)
    if not snapshot.values or not snapshot.next:
        return None
    async with asyncio.timeout(timeout_seconds):
        async for _ in graph.astream(
            Command(resume=decision), config, stream_mode="custom"
        ):
            pass
    snapshot = await graph.aget_state(config)
    return snapshot.values
