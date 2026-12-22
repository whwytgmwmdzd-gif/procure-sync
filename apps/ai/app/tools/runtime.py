"""工具执行层：参数校验、超时、异常转换、确认 token 与调用日志。"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from psycopg_pool import AsyncConnectionPool
from pydantic import ValidationError

from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore
from app.services.traces import record_trace
from app.tools.handlers import ToolContext, failure
from app.tools.registry import ToolSpec

logger = logging.getLogger(__name__)


@dataclass
class ToolExecution:
    """一次工具执行的模型可见结果与前端可见确认信息。"""

    tool_name: str
    result: dict[str, Any]
    status: str
    duration_ms: int
    confirmation: dict[str, Any] | None = None
    # 回执记录数据来源接口与观测时间，回答里的业务数字据此可追溯。
    receipt: dict[str, Any] | None = None


def _build_receipt(
    trace_id: str, tool_name: str, source_scope: str, status: str
) -> dict[str, Any]:
    """生成一次工具调用回执；result_ref 同时写入日志和模型上下文。"""
    return {
        "result_ref": f"{tool_name}:{trace_id}:{uuid4().hex[:8]}",
        "source_scope": source_scope,
        "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": status,
    }


def _validation_message(error: ValidationError) -> str:
    """把 Pydantic 英文校验错误转换为模型可执行的中文提示。"""
    parts = []
    for item in error.errors():
        field = ".".join(str(part) for part in item.get("loc", ())) or "参数"
        kind = item.get("type", "")
        context = item.get("ctx") or {}
        if kind == "missing":
            parts.append(f"{field} 缺少必填参数")
        elif kind in ("greater_than", "greater_than_equal"):
            parts.append(f"{field} 必须大于 {context.get('gt', 0)}")
        elif kind in ("less_than", "less_than_equal"):
            parts.append(f"{field} 超出允许上限")
        elif kind in ("string_too_short",):
            parts.append(f"{field} 不能为空")
        elif kind in ("string_too_long",):
            parts.append(f"{field} 长度超出限制")
        elif kind in ("too_short",):
            parts.append(f"{field} 至少需要 {context.get('min_length', 1)} 项")
        elif kind in ("too_long",):
            parts.append(f"{field} 数量超出限制")
        else:
            parts.append(f"{field} 不合法（{item.get('msg', '格式错误')}）")
    return "参数校验失败：" + "；".join(parts)


class ToolRuntime:
    """执行工具并把所有可控异常收敛为 ok/data/error 结构。"""

    def __init__(
        self,
        registry: dict[str, ToolSpec],
        confirmations: ConfirmationStore,
        pool: AsyncConnectionPool,
    ):
        """注册表与确认仓库由应用生命周期创建，执行器本身无全局状态。"""
        self.registry = registry
        self.confirmations = confirmations
        self.pool = pool

    async def execute(
        self,
        name: str,
        raw_arguments: Any,
        context: ToolContext,
        trace_id: str,
        token_usage: int | None = None,
        deadline: float | None = None,
    ) -> ToolExecution:
        """运行一个工具；任何失败都返回结构化错误而不是抛给模型。"""
        started = time.perf_counter()
        spec = self.registry.get(name)
        if not spec:
            error = {"code": "unknown_tool", "message": f"不存在名为『{name}』的工具。"}
            execution = ToolExecution(name, failure(error["code"], error["message"]), "error", 0)
            await self._trace(trace_id, name, raw_arguments, execution, token_usage)
            return execution

        # 模型可能虚构未公开的工具名，执行前必须按当前用户权限再过一次。
        if not spec.allowed(context.permissions):
            message = f"当前账号无权使用『{spec.display or name}』，请登录具备权限的账号后重试。"
            execution = ToolExecution(name, failure("forbidden_tool", message), "forbidden", 0)
            await self._trace(trace_id, name, raw_arguments, execution, token_usage)
            return execution

        arguments, parse_error = self._parse_arguments(raw_arguments)
        if parse_error:
            execution = ToolExecution(name, parse_error, "invalid_arguments", 0)
            await self._trace(trace_id, name, raw_arguments, execution, token_usage)
            return execution

        try:
            params = spec.params_model.model_validate(arguments)
        except ValidationError as error:
            message = _validation_message(error)
            execution = ToolExecution(
                name, failure("invalid_arguments", message), "invalid_arguments", 0
            )
            await self._trace(trace_id, name, arguments, execution, token_usage)
            return execution

        timeout = spec.timeout
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                execution = ToolExecution(
                    name,
                    failure(
                        "timeout", f"工具『{spec.display or name}』执行超时，请缩小问题范围后重试。"
                    ),
                    "timeout",
                    0,
                )
                await self._trace(trace_id, name, arguments, execution, token_usage)
                return execution
            timeout = min(timeout, remaining)

        try:
            result = await asyncio.wait_for(spec.handler(params, context), timeout=timeout)
            if not isinstance(result, dict) or "ok" not in result:
                raise ValueError("工具返回结构不符合约定")
        except TimeoutError:
            result = failure(
                "timeout",
                (
                    f"工具『{spec.display or name}』执行超时（{spec.timeout:.1f} 秒），"
                    "请稍后重试或缩小查询范围。"
                ),
            )
        except BusinessError as error:
            result = failure(error.code, error.message)
        except Exception:
            # 未预期异常不把堆栈或请求内容返回给模型，只保留服务端日志。
            logger.exception("工具执行失败：tool=%s trace_id=%s", name, trace_id)
            result = failure("internal_error", "工具执行失败，请稍后重试。")

        duration_ms = int((time.perf_counter() - started) * 1000)
        confirmation = None
        status = "ok" if result.get("ok") else "error"
        if (result.get("error") or {}).get("code") == "timeout":
            status = "timeout"
        if result.get("ok") and spec.confirm_required:
            try:
                confirmation = await self._create_confirmation(spec, result, context, trace_id)
                status = "pending_confirmation"
            except Exception:
                logger.exception("确认凭证创建失败：tool=%s trace_id=%s", name, trace_id)
                result = failure("internal_error", "生成确认凭证失败，请稍后重试。")
                status = "error"
        receipt = _build_receipt(trace_id, name, spec.source_scope, status)
        execution = ToolExecution(name, result, status, duration_ms, confirmation, receipt)
        await self._trace(trace_id, name, arguments, execution, token_usage)
        return execution

    def _parse_arguments(self, raw_arguments: Any) -> tuple[Any, dict[str, Any] | None]:
        """模型通常传 JSON 字符串，mock 直接传对象，两种都要支持。"""
        if raw_arguments is None or raw_arguments == "":
            return {}, None
        if isinstance(raw_arguments, (dict, list)):
            return raw_arguments, None
        try:
            return json.loads(raw_arguments), None
        except (TypeError, ValueError):
            return None, {
                "ok": False,
                "data": None,
                "error": {
                    "code": "invalid_arguments",
                    "message": "工具参数不是合法 JSON，请重新生成参数后再调用。",
                },
            }

    async def _create_confirmation(
        self,
        spec: ToolSpec,
        result: dict[str, Any],
        context: ToolContext,
        trace_id: str,
    ) -> dict[str, Any]:
        """把写入动作暂存为待确认草案，工具结果本身不携带 token。"""
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        payload = data.pop("_write_payload", None)
        if not payload:
            raise ValueError("写入工具缺少待确认载荷")
        preview = data.get("draft", {})
        token, expires_at = await self.confirmations.create(
            tool_name=spec.name,
            trace_id=trace_id,
            authorization=context.authorization,
            payload=payload,
            preview=preview,
            thread_id=context.thread_id,
        )
        return {
            "token": token,
            "expires_at": datetime.fromtimestamp(expires_at, UTC).isoformat(),
            "ttl_seconds": self.confirmations.ttl_seconds,
            "draft": preview,
        }

    async def _trace(
        self,
        trace_id: str,
        tool_name: str,
        arguments: Any,
        execution: ToolExecution,
        token_usage: int | None,
    ) -> None:
        """日志写入失败只记服务端告警，不影响模型对话。"""
        await record_trace(
            self.pool,
            trace_id=trace_id,
            tool_name=tool_name,
            arguments=arguments,
            status=execution.status,
            duration_ms=execution.duration_ms,
            token_usage=token_usage,
            error=execution.result.get("error"),
            receipt=execution.receipt,
        )
