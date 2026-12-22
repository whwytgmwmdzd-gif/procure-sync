"""Agent 与 SSE 层共用的轻量事件定义。"""

from collections.abc import Callable
from typing import Any

# SSE 事件统一使用 (event, payload) 二元组，路由层只负责编码。
AgentEvent = tuple[str, dict[str, Any]]


def event(event_name: str, **payload: Any) -> AgentEvent:
    """构造一个具名 SSE 事件。"""
    return event_name, payload


def emit(writer: Callable[[dict[str, Any]], None], name: str, payload: dict[str, Any]) -> None:
    """通过 LangGraph 自定义流写出一帧事件，前端未知事件会自动忽略。"""
    writer({"event": name, "payload": payload})


def node_event(writer: Callable[[dict[str, Any]], None], node: str, phase: str) -> None:
    """记录节点开始/结束，便于前端或日志观察编排进度。"""
    emit(writer, "node", {"name": node, "phase": phase})
