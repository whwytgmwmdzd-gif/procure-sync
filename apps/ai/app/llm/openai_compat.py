"""OpenAI 兼容流式适配器：负责 HTTP 协议与增量解析，不参与图编排。"""

import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.agent.errors import AgentUpstreamError
from app.config import Settings

logger = logging.getLogger(__name__)


class OpenAICompatAdapter:
    """调用 /chat/completions 流式接口，产出 token 与 tool_calls 事件。"""

    async def complete_chat(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        deadline: float,
    ) -> str:
        """非流式请求整段文本，用于摘要等短任务，失败统一转成上游错误。"""
        remaining = max(deadline - time.monotonic(), 0.1)
        payload = {
            "model": settings.llm_model,
            "stream": False,
            "messages": messages,
        }
        headers = {"Authorization": f"Bearer {settings.llm_api_key.get_secret_value()}"}
        url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
        timeout = httpx.Timeout(remaining, connect=min(10, remaining))
        response = await http.post(url, headers=headers, json=payload, timeout=timeout)
        if response.status_code >= 400:
            logger.warning("模型服务返回 HTTP %s", response.status_code)
            raise AgentUpstreamError(
                "llm_unavailable",
                "模型服务调用失败，请检查模型配置、网络或额度。",
            )
        try:
            data = response.json()
        except ValueError as error:
            raise AgentUpstreamError(
                "llm_invalid_response", "模型返回了无法解析的数据。"
            ) from error
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise AgentUpstreamError("llm_invalid_response", "模型没有返回可用内容。")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise AgentUpstreamError("llm_invalid_response", "模型没有返回可用内容。")
        return content

    def stream_chat(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        deadline: float,
        state: dict[str, Any],
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """解析 SSE 增量；工具调用分片按 index 合并到 state。"""
        return self._stream(settings, http, messages, tools, deadline, state)

    async def _stream(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        deadline: float,
        state: dict[str, Any],
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """实际执行请求并逐帧产出事件。"""
        remaining = max(deadline - time.monotonic(), 0.1)
        payload = {
            "model": settings.llm_model,
            "stream": True,
            "messages": messages,
            "stream_options": {"include_usage": True},
        }
        # 匿名或角色没有可用工具时省略 tools，兼容不接受空数组的模型网关。
        if tools:
            payload["tools"] = tools
        headers = {"Authorization": f"Bearer {settings.llm_api_key.get_secret_value()}"}
        url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
        timeout = httpx.Timeout(remaining, connect=min(10, remaining))

        # 少数兼容网关不认 stream_options，遇到 400 时去掉后重试一次。
        for attempt in range(2):
            async with http.stream(
                "POST", url, headers=headers, json=payload, timeout=timeout
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "ignore")
                    if (
                        attempt == 0
                        and response.status_code == 400
                        and "stream_options" in body
                    ):
                        payload.pop("stream_options", None)
                        continue
                    logger.warning("模型服务返回 HTTP %s", response.status_code)
                    raise AgentUpstreamError(
                        "llm_unavailable",
                        "模型服务调用失败，请检查模型配置、网络或额度。",
                    )
                async for line in response.aiter_lines():
                    if line.startswith("event:"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data:
                        continue
                    if data == "[DONE]":
                        return
                    try:
                        chunk = json.loads(data)
                    except ValueError as error:
                        raise AgentUpstreamError(
                            "llm_invalid_response", "模型返回了无法解析的流式数据。"
                        ) from error
                    if isinstance(chunk, dict) and chunk.get("error"):
                        raise AgentUpstreamError(
                            "llm_unavailable", "模型服务返回错误，请稍后重试。"
                        )
                    if isinstance(chunk, dict) and chunk.get("usage"):
                        state["usage"] = chunk["usage"]
                    for choice in chunk.get("choices", []) if isinstance(chunk, dict) else []:
                        delta = choice.get("delta") or {}
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            state["content"] += content
                            yield "token", {"content": content}
                        for tool_call in delta.get("tool_calls") or []:
                            index = tool_call.get("index", 0)
                            current = state["tool_calls"].setdefault(
                                index,
                                {
                                    "id": "",
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                },
                            )
                            if tool_call.get("id"):
                                current["id"] = tool_call["id"]
                            function = tool_call.get("function") or {}
                            if function.get("name"):
                                current["function"]["name"] += function["name"]
                            if function.get("arguments"):
                                current["function"]["arguments"] += function["arguments"]
                return
