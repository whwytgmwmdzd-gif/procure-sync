"""A2A 进程内事件总线：只服务 SSE 订阅，任务事实仍以数据库为准。"""

import asyncio
from typing import Any


class A2AEventBus:
    """按任务维护订阅队列；多实例部署时其他实例的实时流需重新订阅或轮询。"""

    def __init__(self) -> None:
        """初始化任务到订阅队列的映射，不保存业务状态。"""
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._lock = asyncio.Lock()

    async def subscribe(self, task_id: str) -> asyncio.Queue[dict[str, Any]]:
        """订阅任务更新；队列不设上限，单任务事件量受 Agent 步数护栏约束。"""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        async with self._lock:
            self._subscribers.setdefault(task_id, set()).add(queue)
        return queue

    async def unsubscribe(self, task_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """移除断开连接的订阅者，避免任务结束后仍向失效连接堆积事件。"""
        async with self._lock:
            current = self._subscribers.get(task_id)
            if not current:
                return
            current.discard(queue)
            if not current:
                self._subscribers.pop(task_id, None)

    async def publish(self, task_id: str, event: dict[str, Any]) -> None:
        """向当前进程内所有订阅者广播事件，订阅者断开由各自生成器负责清理。"""
        async with self._lock:
            queues = list(self._subscribers.get(task_id, ()))
        for queue in queues:
            queue.put_nowait(event)

    async def subscriber_count(self, task_id: str) -> int:
        """返回当前订阅者数量，供测试确认流结束后已释放队列。"""
        async with self._lock:
            return len(self._subscribers.get(task_id, ()))
