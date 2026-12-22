"""模型适配协议：只描述“如何产出一段流式对话”，不包含编排逻辑。"""

from collections.abc import AsyncIterator
from typing import Any, Protocol

import httpx

from app.config import Settings


class ChatAdapter(Protocol):
    """供应商适配器需要实现的最小接口。"""

    def stream_chat(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        deadline: float,
        state: dict[str, Any],
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """产出 token 与工具调用增量事件；实现方负责供应商协议差异。"""
        ...

    async def complete_chat(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        deadline: float,
    ) -> str:
        """一次性返回完整文本，供历史摘要等不需要流式输出的任务使用。"""
        ...
