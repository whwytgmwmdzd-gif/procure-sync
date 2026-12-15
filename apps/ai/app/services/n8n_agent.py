"""n8n Webhook 客户端：把工作流最终回答转换成现有 Agent SSE 事件。"""

import hashlib
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.agent.events import AgentEvent, event
from app.config import Settings
from app.schemas.api import ChatMessage

logger = logging.getLogger(__name__)


def _safe_n8n_thread_id(thread_id: str) -> str:
    """上游模型不接受带冒号的会话标识，改为稳定摘要并保持多轮记忆隔离。"""
    return hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:32]


def _latest_user_text(messages: list[ChatMessage]) -> str:
    """提取本轮用户问题，供 n8n Webhook 作为 chatInput 使用。"""
    return next(
        (message.content for message in reversed(messages) if message.role == "user"),
        "",
    )


def _response_payload(payload: Any) -> dict[str, Any]:
    """兼容 n8n 单对象、数组及 data 包装，返回可读取的响应字典。"""
    if isinstance(payload, list) and payload:
        payload = payload[0]
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    if isinstance(data, dict):
        return data
    return payload


def _response_output(payload: Any) -> str:
    """从已规范化的 n8n 响应中读取最终回答文本。"""
    normalized = _response_payload(payload)
    for key in ("output", "text", "content"):
        value = normalized.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _response_sources(payload: Any) -> list[dict[str, Any]]:
    """只保留前端可展示且类型正确的知识库来源字段。"""
    normalized = _response_payload(payload)
    raw_sources = normalized.get("sources")
    if not isinstance(raw_sources, list):
        return []
    sources: list[dict[str, Any]] = []
    for item in raw_sources:
        if not isinstance(item, dict):
            continue
        filename = item.get("filename")
        chunk_index = item.get("chunk_index", item.get("chunkIndex"))
        similarity = item.get("similarity")
        if not isinstance(filename, str) or not filename.strip():
            continue
        if not isinstance(chunk_index, int) or isinstance(chunk_index, bool):
            continue
        if not isinstance(similarity, (int, float)) or isinstance(similarity, bool):
            continue
        sources.append(
            {
                "filename": filename.strip(),
                "chunk_index": chunk_index,
                "similarity": round(float(similarity), 4),
            }
        )
    return sources


def _response_warning(payload: Any) -> str:
    """读取工作流给出的非致命知识库告警，忽略任意对象详情。"""
    normalized = _response_payload(payload)
    warning = normalized.get("warning")
    return warning.strip() if isinstance(warning, str) else ""


async def stream_n8n_agent(
    settings: Settings,
    client: httpx.AsyncClient,
    messages: list[ChatMessage],
    authorization: str,
    user: dict[str, Any],
    thread_id: str,
    use_knowledge_base: bool = True,
) -> AsyncIterator[AgentEvent]:
    """调用受保护的 n8n Webhook，并保留前端已有的 node/token/error 契约。"""
    query = _latest_user_text(messages)
    if not query:
        yield event("error", code="empty_message", message="请输入需要处理的问题。")
        return

    yield event("node", name="n8n_workflow", phase="start")
    try:
        response = await client.post(
            settings.n8n_webhook_url,
            headers={
                "Authorization": authorization,
                "X-Bridge-Token": settings.n8n_bridge_token.get_secret_value(),
            },
            json={
                "chatInput": query,
                "threadId": _safe_n8n_thread_id(thread_id),
                "userId": str(user.get("id") or ""),
                "useKnowledgeBase": use_knowledge_base,
                "messages": [message.model_dump() for message in messages],
            },
        )
    except httpx.HTTPError:
        logger.warning("调用 n8n Webhook 失败", exc_info=True)
        yield event(
            "error",
            code="n8n_unavailable",
            message="n8n 工作流暂时不可用，请检查服务状态后重试。",
        )
        return

    if not response.is_success:
        logger.warning("n8n Webhook 返回异常状态：%s", response.status_code)
        if response.status_code in (401, 403):
            message = "n8n 工作流鉴权失败，请检查桥接密钥。"
            code = "n8n_unauthorized"
        elif response.status_code == 404:
            message = "n8n Webhook 地址不存在，请检查工作流是否已激活。"
            code = "n8n_not_found"
        else:
            message = "n8n 工作流执行失败，请稍后重试。"
            code = "n8n_failed"
        yield event("error", code=code, message=message)
        return

    try:
        payload = response.json()
        output = _response_output(payload)
        sources = _response_sources(payload)
        warning = _response_warning(payload)
    except (ValueError, TypeError):
        output = ""
        sources = []
        warning = ""
    if not output:
        logger.warning("n8n Webhook 响应缺少可展示文本")
        yield event(
            "error",
            code="n8n_empty_response",
            message="n8n 没有返回可展示的回答，请检查工作流响应节点。",
        )
        return

    if warning:
        yield event("warning", message=warning)
    if sources:
        yield event("sources", sources=sources)
    yield event("node", name="n8n_workflow", phase="end")
    yield event("token", content=output)
