"""LangGraph 主编排：准备上下文 → 模型决策 → 工具 → 确认中断 → 恢复 → 回答。"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agent.events import AgentEvent
from app.agent.nodes import (
    apply_confirmation,
    await_confirmation,
    decide,
    execute_tools,
    finalize,
    prepare,
)
from app.agent.state import AgentState, GraphRuntime
from app.config import Settings


def _after_decide(state: AgentState) -> str:
    """模型要求调用工具时进入执行节点，否则直接收尾。"""
    return "tools" if state.get("pending_tool_calls") else "finalize"


def _after_tools(state: AgentState) -> str:
    """写入草案需要人工确认；达到上限则结束，其余情况回到模型。"""
    if state.get("pending_confirmation"):
        return "await_confirmation"
    if state.get("limit_reached"):
        return "finalize"
    return "decide"


def build_agent_graph(
    checkpointer: BaseCheckpointSaver[Any],
    settings: Settings,
):
    """装配可持久化、可中断恢复的 Agent 状态图。"""
    workflow = StateGraph(AgentState)
    workflow.add_node("prepare", prepare)
    workflow.add_node("decide", decide)
    workflow.add_node("tools", execute_tools)
    workflow.add_node("await_confirmation", await_confirmation)
    workflow.add_node("apply_confirmation", apply_confirmation)
    workflow.add_node("finalize", finalize)

    workflow.add_edge(START, "prepare")
    workflow.add_edge("prepare", "decide")
    workflow.add_conditional_edges("decide", _after_decide, ["tools", "finalize"])
    workflow.add_conditional_edges(
        "tools", _after_tools, ["await_confirmation", "finalize", "decide"]
    )
    workflow.add_edge("await_confirmation", "apply_confirmation")
    workflow.add_edge("apply_confirmation", "finalize")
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
