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
from app.services.tool_audit import (
    ToolAuditStore,
    get_audit_store,
    safe_record_audit,
)
from app.services.tool_receipts import ToolReceiptStore, get_receipt_store
from app.services.traces import record_trace
from app.skills.models import ALWAYS_AVAILABLE_TOOLS
from app.tools.circuit import CircuitBreaker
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
        *,
        receipts: ToolReceiptStore | None = None,
        audits: ToolAuditStore | None = None,
        breaker: CircuitBreaker | None = None,
    ):
        """注册表与确认仓库由应用生命周期创建，执行器本身无全局状态。"""
        self.registry = registry
        self.confirmations = confirmations
        self.pool = pool
        # 确认回执与工具 trace 分离：trace 记录每次调用，回执只承载写操作生命周期。
        self.receipts = receipts or get_receipt_store()
        # 全量工具审计独立于确认回执，读工具和拒绝调用也需要留痕。
        self.audits = audits or get_audit_store()
        # 熔断器按工具名共享，读工具连续超时后不影响其他工具。
        self.breaker = breaker or CircuitBreaker()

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
            return await self._finish(
                execution, trace_id, name, raw_arguments, token_usage, spec, context,
                allowed=False, deny_reason="unknown_tool", audit_status="unknown_tool",
            )

        # 技能白名单在执行层二次校验，模型虚构白名单外工具也会被拦截并写审计。
        if (
            context.allowed_tools is not None
            and name not in context.allowed_tools
            and name not in ALWAYS_AVAILABLE_TOOLS
        ):
            skill_label = context.skill_name or context.skill_id or "当前技能"
            message = (
                f"技能『{skill_label}』未授权调用工具『{spec.display or name}』，已拦截。"
            )
            execution = ToolExecution(
                name, failure("skill_tool_not_allowed", message), "forbidden", 0
            )
            return await self._finish(
                execution,
                trace_id,
                name,
                raw_arguments,
                token_usage,
                spec,
                context,
                allowed=False,
                deny_reason="skill_tool_not_allowed",
                audit_status="forbidden",
            )

        # 模型可能虚构未公开的工具名，执行前必须按当前用户权限再过一次。
        if not spec.allowed(context.permissions, authenticated=bool(context.user_id)):
            message = f"当前账号无权使用『{spec.display or name}』，请登录具备权限的账号后重试。"
            execution = ToolExecution(name, failure("forbidden_tool", message), "forbidden", 0)
            return await self._finish(
                execution, trace_id, name, raw_arguments, token_usage, spec, context,
                allowed=False, deny_reason="forbidden_tool", audit_status="forbidden",
            )
        if not spec.enabled:
            message = f"工具『{spec.display or name}』已被管理员停用，请稍后再试。"
            execution = ToolExecution(name, failure("tool_disabled", message), "disabled", 0)
            return await self._finish(
                execution, trace_id, name, raw_arguments, token_usage, spec, context,
                allowed=False, deny_reason="tool_disabled", audit_status="disabled",
            )

        # 熔断窗口内不触达业务接口，直接返回可读错误，避免连续拖慢整轮。
        if not self.breaker.allow(name):
            message = (
                f"工具『{spec.display or name}』连续失败后已短暂熔断，"
                "请稍后再试或缩小查询范围。"
            )
            execution = ToolExecution(name, failure("circuit_open", message), "circuit_open", 0)
            return await self._finish(
                execution, trace_id, name, raw_arguments, token_usage, spec, context,
                allowed=False, deny_reason="circuit_open", audit_status="circuit_open",
            )

        arguments, parse_error = self._parse_arguments(raw_arguments)
        if parse_error:
            execution = ToolExecution(name, parse_error, "invalid_arguments", 0)
            return await self._finish(
                execution, trace_id, name, raw_arguments, token_usage, spec, context,
                allowed=False, deny_reason="invalid_arguments",
                audit_status="invalid_arguments",
            )

        try:
            params = spec.params_model.model_validate(arguments)
        except ValidationError as error:
            message = _validation_message(error)
            execution = ToolExecution(
                name, failure("invalid_arguments", message), "invalid_arguments", 0
            )
            return await self._finish(
                execution, trace_id, name, arguments, token_usage, spec, context,
                arguments=arguments, allowed=False, deny_reason="invalid_arguments",
                audit_status="invalid_arguments",
            )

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
                return await self._finish(
                    execution, trace_id, name, arguments, token_usage, spec, context,
                    arguments=arguments, allowed=True, deny_reason="timeout",
                )
            timeout = min(timeout, remaining)

        result = await self._run_handler(
            spec,
            params,
            context,
            timeout,
            deadline,
            trace_id,
        )

        # 只有可重试的只读工具成功才清零；写工具在确认节点真正执行后另行记录。
        if result.get("ok"):
            self.breaker.record_success(name)
        elif (result.get("error") or {}).get("code") in {
            "timeout",
            "business_unavailable",
            "internal_error",
        }:
            self.breaker.record_failure(
                name,
                spec.circuit_failure_threshold,
                spec.circuit_reset_seconds,
            )

        duration_ms = int((time.perf_counter() - started) * 1000)
        confirmation = None
        status = "ok" if result.get("ok") else "error"
        if (result.get("error") or {}).get("code") == "timeout":
            status = "timeout"
        if result.get("ok") and spec.confirm_required:
            try:
                confirmation = await self._create_confirmation(
                    spec, result, context, trace_id, params.model_dump()
                )
                status = "pending_confirmation"
            except Exception:
                logger.exception("确认凭证创建失败：tool=%s trace_id=%s", name, trace_id)
                result = failure("internal_error", "生成确认凭证失败，请稍后重试。")
                status = "error"
        receipt = _build_receipt(trace_id, name, spec.source_scope, status)
        execution = ToolExecution(name, result, status, duration_ms, confirmation, receipt)
        error = result.get("error") or {}
        error_code = str(error.get("code") or "")
        denied = error_code in {
            "forbidden",
            "forbidden_tool",
            "unauthorized",
            "tool_disabled",
            "unknown_tool",
        }
        return await self._finish(
            execution, trace_id, name, arguments, token_usage, spec, context,
            arguments=arguments, allowed=not denied,
            deny_reason=error_code if denied else "",
            audit_status=error_code if denied else status,
        )

    async def _run_handler(
        self,
        spec: ToolSpec,
        params: Any,
        context: ToolContext,
        timeout: float,
        deadline: float | None,
        trace_id: str,
    ) -> dict[str, Any]:
        """按治理策略执行工具；只读工具允许有限指数退避，写工具绝不自动重试。"""
        attempts = 1
        # 写工具或非幂等工具即使配置了重试次数也不执行重试。
        if spec.idempotent and not spec.confirm_required:
            attempts += max(0, spec.max_retries)
        last_result: dict[str, Any] | None = None
        for attempt in range(attempts):
            current_timeout = timeout
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return failure(
                        "timeout",
                        f"工具『{spec.display or spec.name}』执行超时，请缩小问题范围后重试。",
                    )
                current_timeout = min(current_timeout, remaining)
            try:
                result = await asyncio.wait_for(
                    spec.handler(params, context), timeout=current_timeout
                )
                if not isinstance(result, dict) or "ok" not in result:
                    raise ValueError("工具返回结构不符合约定")
            except TimeoutError:
                result = failure(
                    "timeout",
                    (
                        f"工具『{spec.display or spec.name}』执行超时"
                        f"（{spec.timeout:.1f} 秒），请稍后重试或缩小查询范围。"
                    ),
                )
            except BusinessError as error:
                result = failure(error.code, error.message)
            except Exception:
                # 未预期异常不把堆栈或请求内容返回给模型，只保留服务端日志。
                logger.exception("工具执行失败：tool=%s trace_id=%s", spec.name, trace_id)
                result = failure("internal_error", "工具执行失败，请稍后重试。")
            last_result = result
            if result.get("ok") or not self._retryable(result):
                return result
            if attempt < attempts - 1:
                # 指数退避仍需服从整轮截止时间，不允许重试挤占后续模型调用预算。
                backoff = max(0.0, spec.retry_backoff_seconds) * (2**attempt)
                if deadline is not None and time.monotonic() + backoff >= deadline:
                    return result
                if deadline is not None:
                    remaining = deadline - time.monotonic() - backoff
                    # 剩余预算不足以完成一次完整超时窗口时直接返回，避免重试触发整轮超时。
                    if remaining < max(0.2, spec.timeout * 0.5):
                        return result
                if backoff:
                    await asyncio.sleep(backoff)
        return last_result or failure("internal_error", "工具执行失败，请稍后重试。")

    def _retryable(self, result: dict[str, Any]) -> bool:
        """只有超时和上游暂不可用适合重试，业务拒绝与参数错误不能重放。"""
        return (result.get("error") or {}).get("code") in {
            "timeout",
            "business_unavailable",
        }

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
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """把写入动作暂存为待确认草案，工具结果本身不携带 token。"""
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        payload = data.pop("_write_payload", None)
        if not payload:
            raise ValueError("写入工具缺少待确认载荷")
        preview = data.get("draft", {})
        idempotency_key = uuid4().hex
        token, expires_at = await self.confirmations.create(
            tool_name=spec.name,
            trace_id=trace_id,
            authorization=context.authorization,
            payload=payload,
            preview=preview,
            thread_id=context.thread_id,
            idempotency_key=idempotency_key,
        )
        receipt = await self.receipts.create_pending(
            idempotency_key=idempotency_key,
            run_id=trace_id,
            thread_id=context.thread_id,
            tool_name=spec.name,
            action=str(payload.get("_receipt_action") or spec.name),
            source_scope=spec.source_scope,
            params=params,
            preview=preview,
        )
        return {
            "token": token,
            "expires_at": datetime.fromtimestamp(expires_at, UTC).isoformat(),
            "ttl_seconds": self.confirmations.ttl_seconds,
            "draft": preview,
            "receipt_id": receipt.get("id", ""),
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

    async def _finish(
        self,
        execution: ToolExecution,
        trace_id: str,
        tool_name: str,
        raw_arguments: Any,
        token_usage: int | None,
        spec: ToolSpec | None,
        context: ToolContext,
        *,
        arguments: Any = None,
        allowed: bool = True,
        deny_reason: str = "",
        audit_status: str | None = None,
    ) -> ToolExecution:
        """统一写 trace 与审计，审计失败不会改变工具返回结果。"""
        await self._trace(trace_id, tool_name, raw_arguments, execution, token_usage)
        result = execution.result or {}
        error = result.get("error") or {}
        confirmation = execution.confirmation or {}
        audit_result: dict[str, Any] = {
            "ok": bool(result.get("ok")),
            "data": result.get("data"),
            "error": result.get("error"),
        }
        if context.skill_id:
            # 审计结果附带当前技能版本，便于回溯拒绝是否由技能范围引起。
            audit_result["skill"] = {
                "id": context.skill_id,
                "version": context.skill_version,
                "name": context.skill_name,
            }
        if confirmation:
            confirmation_status = "pending"
        elif spec and not spec.confirm_required:
            confirmation_status = "not_required"
        elif spec and spec.confirm_required and not result.get("ok"):
            confirmation_status = "failed"
        else:
            confirmation_status = ""
        await safe_record_audit(
            self.audits,
            user_id=context.user_id,
            user_name=context.user_name,
            role=context.role,
            department=context.department,
            tool_name=tool_name,
            display=spec.display if spec else tool_name,
            read_write="read" if spec is None or spec.read_only else "write",
            action="tool_call",
            arguments=arguments if arguments is not None else raw_arguments,
            result_status=audit_status or execution.status,
            result=audit_result,
            error_message=str(error.get("message") or ""),
            confirmation_required=bool(spec and spec.confirm_required),
            confirmation_status=confirmation_status,
            run_id=trace_id,
            trace_id=trace_id,
            thread_id=context.thread_id,
            receipt_id=str(confirmation.get("receipt_id") or ""),
            source_scope=spec.source_scope if spec else "",
            source=context.source,
            client=context.client,
            allowed=allowed,
            deny_reason=deny_reason,
            duration_ms=execution.duration_ms,
        )
        return execution
