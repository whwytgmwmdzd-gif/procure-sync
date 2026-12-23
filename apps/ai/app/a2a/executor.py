"""A2A 任务执行器：复用 LangGraph Agent、工具权限、RAG 与审计链路。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver
from psycopg_pool import AsyncConnectionPool

from app.a2a.bus import A2AEventBus
from app.a2a.protocol import (
    artifact_update,
    data_part,
    new_artifact,
    new_message,
    status_update,
    text_part,
)
from app.a2a.store import A2ATaskStore
from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.confirmations import ConfirmationStore
from app.services.embedding import create_embedding
from app.services.knowledge_access import access_context_for_user
from app.services.rag import retrieve_sources

logger = logging.getLogger(__name__)


def _sanitized_confirmation(value: Any) -> dict[str, Any] | None:
    """移除一次性确认 token，只暴露草案与有效期给 A2A 客户端。"""
    if not isinstance(value, dict):
        return None
    return {key: item for key, item in value.items() if key != "token"}


def _stop_state(stop_reason: str, *, confirmation_pending: bool) -> str:
    """把 Agent 停止原因映射为 A2A 任务状态，不把超时或护栏误报为完成。"""
    if confirmation_pending:
        return "input-required"
    if stop_reason in {"", "completed"}:
        return "completed"
    return "failed"


class A2ATaskRunner:
    """在后台运行采购助手任务，并把过程事件写入任务快照与 SSE 总线。"""

    def __init__(
        self,
        settings: Settings,
        http: httpx.AsyncClient | None,
        pool: AsyncConnectionPool | None,
        confirmations: ConfirmationStore,
        checkpointer: BaseCheckpointSaver[Any],
        store: A2ATaskStore,
        bus: A2AEventBus,
        audits: Any = None,
        receipts: Any = None,
    ) -> None:
        """保存一次运行所需的依赖；Authorization 只在单个任务内存中传递。"""
        self.settings = settings
        self.http = http
        self.pool = pool
        self.confirmations = confirmations
        self.checkpointer = checkpointer
        self.store = store
        self.bus = bus
        self.audits = audits
        self.receipts = receipts
        self._running: dict[str, asyncio.Task[None]] = {}
        self._finished: dict[str, asyncio.Event] = {}

    def is_running(self, task_id: str) -> bool:
        """判断任务是否仍有后台协程，跨实例恢复的任务只以数据库状态为准。"""
        current = self._running.get(task_id)
        return bool(current and not current.done())

    async def wait(self, task_id: str, timeout: float) -> bool:
        """等待任务结束事件；超时返回 False，由路由返回当前工作状态。"""
        finished = self._finished.get(task_id)
        if finished is None:
            return False
        try:
            await asyncio.wait_for(finished.wait(), timeout=timeout)
        except TimeoutError:
            return False
        return True

    async def start(
        self,
        *,
        task_id: str,
        query: str,
        authorization: str,
        user: dict[str, Any],
        client_label: str,
    ) -> None:
        """启动后台任务；同一任务重复启动会被拒绝，避免产生两条执行链路。"""
        if self.is_running(task_id):
            return
        finished = asyncio.Event()
        self._finished[task_id] = finished
        current = asyncio.create_task(
            self._run(
                task_id=task_id,
                query=query,
                authorization=authorization,
                user=user,
                client_label=client_label,
            ),
            name=f"a2a-task-{task_id}",
        )
        self._running[task_id] = current

    async def cancel(self, task_id: str) -> None:
        """取消本进程内的执行协程；数据库状态由路由先行原子更新。"""
        current = self._running.get(task_id)
        if current and not current.done():
            current.cancel()
            try:
                await current
            except asyncio.CancelledError:
                pass

    async def _run(
        self,
        *,
        task_id: str,
        query: str,
        authorization: str,
        user: dict[str, Any],
        client_label: str,
    ) -> None:
        """执行一次任务并把最终状态写入数据库，异常统一收敛为 failed。"""
        try:
            record = await self.store.set_state(task_id, "working")
            if record is None or record["state"] != "working":
                return
            await self._emit(
                task_id,
                record["context_id"],
                status_update(
                    task_id,
                    record["context_id"],
                    "working",
                    message=new_message(
                        "agent",
                        "采购助手已开始处理任务。",
                        task_id=task_id,
                        context_id=record["context_id"],
                    ),
                ),
            )

            hits, sources, retrieval_warning = await self._retrieve(query, user)
            if sources:
                artifact = new_artifact(
                    "知识库来源",
                    [data_part({"sources": sources})],
                    description="本轮回答引用的已发布采购知识库片段",
                )
                await self._persist_artifact(task_id, record["context_id"], artifact)
            if retrieval_warning:
                await self._emit(
                    task_id,
                    record["context_id"],
                    status_update(
                        task_id,
                        record["context_id"],
                        "working",
                        message=new_message(
                            "agent",
                            retrieval_warning,
                            task_id=task_id,
                            context_id=record["context_id"],
                        ),
                    ),
                )

            answer = ""
            stop_reason = ""
            run_error: dict[str, Any] | None = None
            confirmation_pending = False
            async for name, payload in self._stream(
                task_id=task_id,
                query=query,
                hits=hits,
                authorization=authorization,
                user=user,
                client_label=client_label,
            ):
                if name == "token":
                    answer += str(payload.get("content") or "")
                elif name == "tool_call":
                    display = str(payload.get("display") or payload.get("name") or "工具")
                    await self._emit(
                        task_id,
                        record["context_id"],
                        status_update(
                            task_id,
                            record["context_id"],
                            "working",
                            message=new_message(
                                "agent",
                                f"正在调用{display}。",
                                task_id=task_id,
                                context_id=record["context_id"],
                            ),
                        ),
                    )
                elif name == "tool_result":
                    confirmation = _sanitized_confirmation(payload.get("confirmation"))
                    if confirmation is not None:
                        confirmation_pending = True
                    display = str(payload.get("display") or payload.get("name") or "工具")
                    result = {
                        "tool": payload.get("name"),
                        "display": display,
                        "status": payload.get("status"),
                        "ok": bool(payload.get("ok")),
                        "data": payload.get("data"),
                        "error": payload.get("error"),
                    }
                    if confirmation is not None:
                        result["confirmation"] = confirmation
                    artifact = new_artifact(
                        f"工具结果 · {display}",
                        [data_part(result)],
                        description="采购助手工具调用的结构化结果",
                    )
                    await self._persist_artifact(task_id, record["context_id"], artifact)
                elif name == "sources":
                    raw_sources = payload.get("sources")
                    if isinstance(raw_sources, list) and raw_sources:
                        artifact = new_artifact(
                            "知识库来源",
                            [data_part({"sources": raw_sources})],
                            description="Agent 检索到的采购知识库来源",
                        )
                        await self._persist_artifact(
                            task_id, record["context_id"], artifact
                        )
                elif name == "warning":
                    # 无真实模型 Key 时明确提示演示模式，避免客户端把 mock 完成当成生产结果。
                    warning = str(payload.get("message") or "").strip()
                    if warning:
                        artifact = new_artifact(
                            "执行提示",
                            [text_part(warning)],
                            description="A2A 任务的运行模式或降级提示",
                        )
                        await self._persist_artifact(
                            task_id, record["context_id"], artifact
                        )
                elif name == "error":
                    run_error = {
                        "code": str(payload.get("code") or "agent_failed"),
                        "message": str(payload.get("message") or "采购助手处理失败。"),
                    }
                elif name == "done":
                    stop_reason = str(payload.get("stop_reason") or "completed")

            if answer.strip():
                artifact = new_artifact(
                    "助手回复",
                    [text_part(answer.strip())],
                    description="A2A 任务最终回答",
                )
                await self._persist_artifact(task_id, record["context_id"], artifact)

            if run_error is not None:
                state = "failed"
                status_text = str(run_error.get("message") or "采购助手处理失败。")
                task_error: dict[str, Any] | None = run_error
            else:
                state = _stop_state(stop_reason, confirmation_pending=confirmation_pending)
                task_error = None
                if state == "input-required":
                    status_text = (
                        "已生成待确认的写操作草案。请到采购协同 Web 界面核对并确认；"
                        "A2A 当前阶段不提供确认方法，确认前不会写入业务数据。"
                    )
                elif state == "failed":
                    status_text = f"采购助手未正常完成本轮任务：{stop_reason or '未知原因'}。"
                else:
                    status_text = "采购助手已完成任务。"

            final_message = new_message(
                "agent",
                status_text,
                task_id=task_id,
                context_id=record["context_id"],
            )
            await self.store.append_message(task_id, final_message)
            updated = await self.store.set_state(
                task_id,
                state,
                message=final_message,
                error=task_error,
                final=state != "input-required",
            )
            if updated is None or updated["state"] != state:
                return
            await self._emit(
                task_id,
                record["context_id"],
                status_update(
                    task_id,
                    record["context_id"],
                    state,
                    message=final_message,
                    final=True,
                ),
            )
        except asyncio.CancelledError:
            # 取消状态已由路由写入数据库，协程只负责释放自身资源。
            raise
        except Exception as error:
            logger.exception("A2A 任务执行失败：task_id=%s", task_id)
            record = await self.store.get(task_id)
            if record and record["state"] not in {"canceled", "completed", "failed", "rejected"}:
                message = new_message(
                    "agent",
                    "采购助手执行失败，请稍后重试。",
                    task_id=task_id,
                    context_id=record["context_id"],
                )
                updated = await self.store.set_state(
                    task_id,
                    "failed",
                    message=message,
                    error={"code": "internal_error", "message": str(error)[:500]},
                    final=True,
                )
                if updated and updated["state"] == "failed":
                    await self._emit(
                        task_id,
                        record["context_id"],
                        status_update(
                            task_id,
                            record["context_id"],
                            "failed",
                            message=message,
                            final=True,
                        ),
                    )
        finally:
            self._running.pop(task_id, None)
            finished = self._finished.get(task_id)
            if finished is not None:
                finished.set()

    async def _stream(
        self,
        *,
        task_id: str,
        query: str,
        hits: list[dict[str, Any]],
        authorization: str,
        user: dict[str, Any],
        client_label: str,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """调用现有 LangGraph 门面，来源标记为 a2a 以便工具审计区分入口。"""
        messages = [ChatMessage(role="user", content=query)]
        deadline = time.monotonic() + self.settings.agent_timeout_seconds
        async for item in stream_agent(
            self.settings,
            self.http,
            self.pool,
            self.confirmations,
            messages,
            hits,
            authorization,
            deadline=deadline,
            user=user,
            thread_id=f"a2a:{task_id}",
            run_id=task_id,
            checkpointer=self.checkpointer,
            source="a2a",
            client=client_label,
            receipts=self.receipts,
            audits=self.audits,
        ):
            yield item

    async def _retrieve(
        self,
        query: str,
        user: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
        """按当前账号的部门与角色检索知识库；失败时降级为无引用并返回提示。"""
        if not self.settings.a2a_use_knowledge_base or self.pool is None:
            return [], [], ""
        try:
            provider = create_embedding(self.settings, self.http)
            timeout = max(1.0, min(15.0, self.settings.agent_timeout_seconds / 2))
            hits, sources = await asyncio.wait_for(
                retrieve_sources(
                    self.pool,
                    provider,
                    query,
                    self.settings.kb_top_k,
                    self.settings.kb_min_similarity,
                    settings=self.settings,
                    http=self.http,
                    history=[ChatMessage(role="user", content=query)],
                    access=access_context_for_user(user),
                    timings={},
                ),
                timeout=timeout,
            )
            return hits, sources, ""
        except Exception:
            logger.warning("A2A 知识库检索失败，继续无引用问答", exc_info=True)
            return [], [], "知识库检索失败，本轮仅使用通用对话与业务工具。"

    async def _persist_artifact(
        self,
        task_id: str,
        context_id: str,
        artifact: dict[str, Any],
    ) -> None:
        """先落库再广播，避免 SSE 客户端看到无法在 tasks/get 复查的产物。"""
        updated = await self.store.add_artifact(task_id, artifact)
        if updated is None:
            return
        await self._emit(
            task_id,
            context_id,
            artifact_update(task_id, context_id, artifact, last_chunk=True),
        )

    async def _emit(
        self,
        task_id: str,
        context_id: str,
        event: dict[str, Any],
    ) -> None:
        """持久化可回放事件后广播，事件序号用于重新订阅时跳过已消费部分。"""
        seq = await self.store.add_event(task_id, str(event["kind"]), event)
        await self.bus.publish(task_id, {"seq": seq, "event": event})
