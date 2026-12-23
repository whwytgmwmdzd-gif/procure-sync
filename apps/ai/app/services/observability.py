"""AI 运行观测、用户反馈与 Bad Case 候选：只访问 ai schema。"""

import logging
import math
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import yaml
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

# 观测数据写入失败不能阻断聊天，因此只记录服务端日志。
logger = logging.getLogger(__name__)

# 点踩原因固定为前端可选项，避免自由文本污染聚合口径。
FEEDBACK_REASONS: tuple[str, ...] = (
    "irrelevant",
    "wrong_answer",
    "inaccurate_citation",
    "incomplete",
    "other",
)

# 点踩原因的稳定中文标签，API、导出 YAML 与页面共用同一口径。
FEEDBACK_REASON_LABELS: dict[str, str] = {
    "irrelevant": "答非所问",
    "wrong_answer": "答案错误",
    "inaccurate_citation": "引用不准",
    "incomplete": "信息不全",
    "other": "其他",
}

# 这些停止原因说明本轮没有正常完成；取消与客户端断开单独归为中止。
FAILURE_STOP_REASONS = {
    "timeout",
    "step_limit",
    "model_limit",
    "tool_limit",
    "duplicate_tool_call",
    "write_failed",
    "write_unknown",
    "agent_failed",
    "n8n_failed",
    "llm_unavailable",
    "llm_invalid_response",
    "unauthorized",
}

# 统计工具失败率时把确认中与已确认都视为调用成功，真正失败的是错误类状态。
TOOL_SUCCESS_STATUSES = {"ok", "pending_confirmation", "confirmed"}

# 只有终态运行进入成功率、失败率与耗时分位数，等待确认不污染分母。
TERMINAL_RUN_STATUSES = {"completed", "failed", "stopped"}


def utc_now() -> datetime:
    """统一生成带 UTC 时区的观测时间，避免 PostgreSQL 与会话本地时间混用。"""
    return datetime.now(UTC)


def ensure_aware(value: datetime | None) -> datetime | None:
    """兼容未带时区的查询参数，缺失时区按 UTC 解释。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def iso_value(value: Any) -> str:
    """把时间列转换为前端稳定的 ISO 8601 字符串。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def truncate_text(value: Any, limit: int) -> str:
    """截断问题与回答摘要，避免观测记录无限膨胀。"""
    return str(value or "").strip()[:limit]


def percentile(values: list[int | float], ratio: float) -> float | None:
    """按线性插值计算分位数；空样本返回 None，供前端显示占位符。"""
    if not values:
        return None
    ordered = sorted(float(item) for item in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * max(0.0, min(1.0, ratio))
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def classify_run_outcome(
    stop_reason: str,
    *,
    pending_confirmation: bool = False,
    handoff_pending: bool = False,
    error: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """把图停止原因映射为运行终态与可筛选的 stop_reason。"""
    normalized = str(stop_reason or "").strip()
    # 转人工在检查点中断，等待期间既不算完成也不算失败。
    if handoff_pending and normalized in {"", "completed", "handoff_pending"}:
        return "waiting_handoff", "handoff_pending"
    if pending_confirmation and not normalized:
        return "waiting_confirmation", "confirmation_pending"
    if error and normalized in {"", "completed", "confirmed"}:
        return "failed", str(error.get("code") or "failed")
    if normalized in {"", "completed", "confirmed"} and not error:
        return "completed", "completed"
    if normalized in {"cancelled", "client_disconnected"}:
        return "stopped", normalized
    if normalized in FAILURE_STOP_REASONS or error:
        return "failed", normalized or str((error or {}).get("code") or "failed")
    return "failed", normalized or "failed"


def _span_tokens(span: dict[str, Any]) -> int:
    """模型 span 优先使用供应商 total_tokens，缺失时用输入加输出补算。"""
    total = span.get("total_tokens")
    if isinstance(total, (int, float)):
        return max(0, int(total))
    return max(0, int(span.get("input_tokens") or 0)) + max(
        0, int(span.get("output_tokens") or 0)
    )


def _distribution(
    rows: list[dict[str, Any]],
    name_key: str,
) -> list[dict[str, Any]]:
    """按节点或工具名称聚合耗时分布，输出平均、P95 与总耗时。"""
    grouped: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get(name_key) or "unknown")].append(
            max(0, int(row.get("duration_ms") or 0))
        )
    result = []
    for name, durations in grouped.items():
        total = sum(durations)
        result.append(
            {
                "name": name,
                "count": len(durations),
                "avg_ms": round(total / len(durations), 1),
                "p95_ms": round(percentile(durations, 0.95) or 0, 1),
                "total_ms": total,
            }
        )
    return sorted(result, key=lambda item: (-item["total_ms"], item["name"]))


def aggregate_metrics(
    runs: list[dict[str, Any]],
    spans: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    feedback: list[dict[str, Any]],
    bad_cases: dict[str, int] | None = None,
) -> dict[str, Any]:
    """汇总运行、模型、工具与反馈指标；纯函数便于固定夹具单测。"""
    run_ids = {str(run.get("id")) for run in runs}
    related_spans = [
        span for span in spans if not run_ids or str(span.get("run_id")) in run_ids
    ]
    related_tools = [
        tool for tool in tools if not run_ids or str(tool.get("run_id")) in run_ids
    ]
    terminal = [
        run for run in runs if str(run.get("status") or "") in TERMINAL_RUN_STATUSES
    ]
    completed = [run for run in terminal if str(run.get("status")) == "completed"]
    failed = [run for run in terminal if str(run.get("status")) == "failed"]
    stopped = [run for run in terminal if str(run.get("status")) == "stopped"]
    terminal_count = len(terminal)
    success_rate = round(len(completed) / terminal_count, 4) if terminal_count else None
    failure_count = len(failed) + len(stopped)
    failure_rate = round(failure_count / terminal_count, 4) if terminal_count else None

    durations = [max(0, int(run.get("duration_ms") or 0)) for run in terminal]
    # 每个运行只取最早产生内容 token 的模型 span，避免多轮工具调用重复计 TTFT。
    first_model_by_run: dict[str, dict[str, Any]] = {}
    for span in sorted(
        related_spans,
        key=lambda item: str(item.get("started_at") or ""),
    ):
        if span.get("span_kind") != "model" or span.get("ttft_ms") is None:
            continue
        run_key = str(span.get("run_id"))
        first_model_by_run.setdefault(run_key, span)
    ttfts = [
        max(0, int(span.get("ttft_ms") or 0)) for span in first_model_by_run.values()
    ]
    model_spans = [
        span for span in related_spans if str(span.get("span_kind")) == "model"
    ]
    input_tokens = sum(max(0, int(span.get("input_tokens") or 0)) for span in model_spans)
    output_tokens = sum(max(0, int(span.get("output_tokens") or 0)) for span in model_spans)
    token_total = sum(_span_tokens(span) for span in model_spans)

    node_spans = [
        span for span in related_spans if str(span.get("span_kind")) == "node"
    ]
    retrieval_spans = [
        span for span in related_spans if str(span.get("span_kind")) == "retrieval"
    ]
    model_distribution = _distribution(model_spans, "model_name")
    node_distribution = _distribution(node_spans, "name")
    retrieval_distribution = _distribution(retrieval_spans, "name")

    tool_rows = [
        {**tool, "name": tool.get("tool_name") or "unknown"} for tool in related_tools
    ]
    tool_distribution = _distribution(tool_rows, "name")
    tool_success = sum(
        1 for tool in related_tools if str(tool.get("status")) in TOOL_SUCCESS_STATUSES
    )
    tool_failure = sum(
        1 for tool in related_tools if str(tool.get("status")) not in TOOL_SUCCESS_STATUSES
    )
    tool_total = tool_success + tool_failure
    for item in tool_distribution:
        matching = [
            tool for tool in tool_rows if str(tool.get("name")) == str(item["name"])
        ]
        success = sum(
            1 for tool in matching if str(tool.get("status")) in TOOL_SUCCESS_STATUSES
        )
        failures = len(matching) - success
        item["success_count"] = success
        item["failure_count"] = failures
        item["failure_rate"] = round(failures / len(matching), 4) if matching else None

    likes = sum(1 for item in feedback if int(item.get("rating") or 0) == 1)
    dislikes = sum(1 for item in feedback if int(item.get("rating") or 0) == -1)
    reason_counts: Counter[str] = Counter()
    for item in feedback:
        if int(item.get("rating") or 0) != -1:
            continue
        raw_reasons = item.get("reasons") or []
        if not isinstance(raw_reasons, (list, tuple)):
            continue
        for reason in raw_reasons:
            if isinstance(reason, str) and reason in FEEDBACK_REASON_LABELS:
                reason_counts[reason] += 1
    reason_distribution = [
        {
            "reason": reason,
            "label": FEEDBACK_REASON_LABELS[reason],
            "count": count,
        }
        for reason, count in sorted(
            reason_counts.items(), key=lambda item: (-item[1], item[0])
        )
    ]

    return {
        "runs": {
            "total": len(runs),
            "terminal": terminal_count,
            "completed": len(completed),
            "failed": len(failed),
            "stopped": len(stopped),
            "waiting_confirmation": sum(
                1 for run in runs if str(run.get("status")) == "waiting_confirmation"
            ),
            "waiting_handoff": sum(
                1 for run in runs if str(run.get("status")) == "waiting_handoff"
            ),
            "running": sum(1 for run in runs if str(run.get("status")) == "running"),
            "success_rate": success_rate,
            "failure_rate": failure_rate,
            "avg_duration_ms": round(sum(durations) / len(durations), 1)
            if durations
            else None,
            "p95_duration_ms": round(percentile(durations, 0.95) or 0, 1)
            if durations
            else None,
        },
        "models": {
            "calls": len(model_spans),
            "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 1) if ttfts else None,
            "p95_ttft_ms": round(percentile(ttfts, 0.95) or 0, 1) if ttfts else None,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": token_total,
            "distribution": model_distribution,
        },
        "nodes": node_distribution,
        "retrieval": retrieval_distribution,
        "tools": {
            "calls": tool_total,
            "failure_rate": round(tool_failure / tool_total, 4) if tool_total else None,
            "distribution": tool_distribution,
        },
        "feedback": {
            "likes": likes,
            "dislikes": dislikes,
            "reasons": reason_distribution,
        },
        "bad_cases": {
            "agent": int((bad_cases or {}).get("agent") or 0),
            "rag": int((bad_cases or {}).get("rag") or 0),
        },
    }


class RunObserver:
    """单次运行的内存采集器，结束时一次性写入数据库。"""

    def __init__(
        self,
        run_id: str,
        *,
        thread_id: str = "",
        user_id: str = "",
        conversation_id: str | None = None,
        title: str = "",
        prompt_version: str = "",
        metadata: dict[str, Any] | None = None,
    ):
        """记录运行归属与初始摘要；不保存 Authorization 或完整业务数据。"""
        # 本次运行 UUID，与工具日志 trace_id 保持一致。
        self.run_id = str(run_id)
        # 会话线程标识，确认恢复时沿用同一条运行。
        self.thread_id = str(thread_id or "")
        # 发起用户标识，用于后台筛选与归属隔离。
        self.user_id = str(user_id or "")
        # 持久化会话 UUID；匿名或无历史时为空。
        self.conversation_id = str(conversation_id or "") or None
        # 运行标题，默认取自用户问题摘要。
        self.title = truncate_text(title, 120)
        # 提示词版本，写入每个模型 span 便于定位答案漂移。
        self.prompt_version = str(prompt_version or "")
        # 问题、回答摘要与来源数量等可查询元数据。
        self.metadata: dict[str, Any] = dict(metadata or {})
        # 内存缓冲的节点、模型与检索 span。
        self.spans: list[dict[str, Any]] = []
        # 运行开始时间与单调时钟，用于计算活跃耗时。
        self.created_at = utc_now()
        # 单调时钟起点，避免系统时间调整影响耗时。
        self._started = time.perf_counter()
        # 标记是否已写入数据库，避免重复刷写产生重复统计。
        self.persisted = False

    def add_span(
        self,
        kind: str,
        name: str,
        *,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
        duration_ms: int | None = None,
        status: str = "ok",
        error: dict[str, Any] | None = None,
        ttft_ms: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        model_name: str = "",
        prompt_version: str = "",
        attributes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """追加一个时间线片段；时间缺失时按耗时倒推开始时间。"""
        ended = ensure_aware(ended_at) or utc_now()
        started = ensure_aware(started_at)
        if duration_ms is None:
            duration_ms = (
                max(0, int((ended - started).total_seconds() * 1000)) if started else 0
            )
        if started is None:
            started = ended - timedelta(milliseconds=max(0, int(duration_ms)))
        span = {
            "id": str(uuid4()),
            "run_id": self.run_id,
            "span_kind": str(kind),
            "name": str(name),
            "status": str(status or "ok"),
            "started_at": started,
            "ended_at": ended,
            "duration_ms": max(0, int(duration_ms)),
            "ttft_ms": ttft_ms,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "model_name": str(model_name or ""),
            "prompt_version": str(prompt_version or ""),
            "attributes": dict(attributes or {}),
            "error": error,
        }
        self.spans.append(span)
        return span

    def record_model(
        self,
        *,
        started_at: datetime,
        ended_at: datetime,
        model_name: str,
        status: str = "ok",
        ttft_ms: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        error: dict[str, Any] | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        """记录一次模型调用，统一补齐提示词版本与模型名。"""
        self.add_span(
            "model",
            model_name or "model",
            started_at=started_at,
            ended_at=ended_at,
            status=status,
            error=error,
            ttft_ms=ttft_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            model_name=model_name,
            prompt_version=self.prompt_version,
            attributes=attributes,
        )

    def set_output(
        self,
        answer: str,
        *,
        sources: list[dict[str, Any]] | None = None,
        warning: str = "",
    ) -> None:
        """补充回答摘要与来源数量，供管理员详情快速判断 Bad Case。"""
        self.metadata["answer"] = truncate_text(answer, 4000)
        self.metadata["sources_count"] = len(sources or [])
        self.metadata["warning"] = truncate_text(warning, 500)

    def set_message_id(self, message_id: str) -> None:
        """记录助手消息 ID，使反馈与运行详情可以准确关联。"""
        if message_id:
            self.metadata["assistant_message_id"] = str(message_id)

    def elapsed_ms(self) -> int:
        """返回当前运行活跃耗时；确认恢复会由数据库累加两次执行。"""
        return max(0, int((time.perf_counter() - self._started) * 1000))


async def persist_observer(
    pool: AsyncConnectionPool | None,
    observer: RunObserver | None,
    status: str,
    stop_reason: str,
    error: dict[str, Any] | None = None,
) -> bool:
    """事务写入运行与全部 span；任何数据库异常都降级为服务端日志。"""
    if pool is None or observer is None or observer.persisted:
        return False
    observer.persisted = True
    try:
        run_uuid = UUID(observer.run_id)
        conversation_uuid = (
            UUID(observer.conversation_id) if observer.conversation_id else None
        )
    except (TypeError, ValueError):
        logger.warning("运行观测标识不是合法 UUID：run_id=%s", observer.run_id)
        return False
    finished_at = utc_now()
    duration_ms = observer.elapsed_ms()
    try:
        async with pool.connection() as connection:
            await connection.execute(
                """
                INSERT INTO ai.runs
                    (id, user_id, thread_id, conversation_id, title, status,
                     stop_reason, error, metadata, duration_ms, created_at,
                     updated_at, finished_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), %s)
                ON CONFLICT (id) DO UPDATE
                SET user_id = CASE
                        WHEN ai.runs.user_id = '' THEN EXCLUDED.user_id
                        ELSE ai.runs.user_id
                    END,
                    thread_id = CASE
                        WHEN ai.runs.thread_id = '' THEN EXCLUDED.thread_id
                        ELSE ai.runs.thread_id
                    END,
                    conversation_id = COALESCE(ai.runs.conversation_id, EXCLUDED.conversation_id),
                    title = CASE
                        WHEN ai.runs.title = '' THEN EXCLUDED.title
                        ELSE ai.runs.title
                    END,
                    status = EXCLUDED.status,
                    stop_reason = EXCLUDED.stop_reason,
                    error = COALESCE(EXCLUDED.error, ai.runs.error),
                    metadata = ai.runs.metadata || EXCLUDED.metadata,
                    duration_ms = ai.runs.duration_ms + EXCLUDED.duration_ms,
                    created_at = LEAST(ai.runs.created_at, EXCLUDED.created_at),
                    updated_at = now(),
                    finished_at = GREATEST(
                        COALESCE(ai.runs.finished_at, EXCLUDED.finished_at),
                        EXCLUDED.finished_at
                    )
                """,
                (
                    run_uuid,
                    observer.user_id,
                    observer.thread_id,
                    conversation_uuid,
                    observer.title,
                    status,
                    stop_reason or "completed",
                    Jsonb(error) if error else None,
                    Jsonb(observer.metadata),
                    duration_ms,
                    observer.created_at,
                    finished_at,
                ),
            )
            for span in observer.spans:
                await connection.execute(
                    """
                    INSERT INTO ai.spans
                        (id, run_id, span_kind, name, status, started_at, ended_at,
                         duration_ms, ttft_ms, input_tokens, output_tokens,
                         total_tokens, model_name, prompt_version, attributes, error)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        UUID(str(span["id"])),
                        run_uuid,
                        span["span_kind"],
                        span["name"],
                        span["status"],
                        span["started_at"],
                        span["ended_at"],
                        span["duration_ms"],
                        span["ttft_ms"],
                        span["input_tokens"],
                        span["output_tokens"],
                        span["total_tokens"],
                        span["model_name"],
                        span["prompt_version"],
                        Jsonb(span["attributes"] or {}),
                        Jsonb(span["error"]) if span["error"] else None,
                    ),
                )
        return True
    except Exception:
        logger.warning(
            "运行观测写入失败：run_id=%s spans=%d",
            observer.run_id,
            len(observer.spans),
            exc_info=True,
        )
        return False


def _run_row(row: dict[str, Any]) -> dict[str, Any]:
    """统一运行记录字段，兼容旧运行没有 finished_at 的情况。"""
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    return {
        "id": str(row.get("id")),
        "user_id": str(row.get("user_id") or ""),
        "thread_id": str(row.get("thread_id") or ""),
        "conversation_id": str(row.get("conversation_id") or ""),
        "title": str(row.get("title") or "未命名运行"),
        "status": str(row.get("status") or "running"),
        "stop_reason": str(row.get("stop_reason") or ""),
        "error": row.get("error"),
        "metadata": metadata,
        "duration_ms": int(row.get("duration_ms") or 0),
        "token_total": int(row.get("token_total") or 0),
        "span_count": int(row.get("span_count") or 0),
        "tool_call_count": int(row.get("tool_call_count") or 0),
        "created_at": iso_value(row.get("created_at")),
        "finished_at": iso_value(row.get("finished_at")),
        "updated_at": iso_value(row.get("updated_at")),
    }


def _span_row(row: dict[str, Any]) -> dict[str, Any]:
    """统一 span 结构，缺失字段补默认值以兼容旧记录。"""
    return {
        "id": str(row.get("id")),
        "run_id": str(row.get("run_id")),
        "kind": "span",
        "span_kind": str(row.get("span_kind") or "node"),
        "name": str(row.get("name") or "unknown"),
        "status": str(row.get("status") or "ok"),
        "started_at": iso_value(row.get("started_at")),
        "ended_at": iso_value(row.get("ended_at")),
        "duration_ms": int(row.get("duration_ms") or 0),
        "ttft_ms": row.get("ttft_ms"),
        "input_tokens": row.get("input_tokens"),
        "output_tokens": row.get("output_tokens"),
        "total_tokens": row.get("total_tokens"),
        "model_name": str(row.get("model_name") or ""),
        "prompt_version": str(row.get("prompt_version") or ""),
        "attributes": row.get("attributes") if isinstance(row.get("attributes"), dict) else {},
        "error": row.get("error"),
    }


def _tool_timeline_row(row: dict[str, Any]) -> dict[str, Any]:
    """把工具日志转换成与 span 对齐的时间线结构。"""
    created_at = ensure_aware(row.get("created_at"))
    duration_ms = max(0, int(row.get("duration_ms") or 0))
    started_at = (
        created_at - timedelta(milliseconds=duration_ms)
        if isinstance(created_at, datetime)
        else None
    )
    return {
        "id": str(row.get("id")),
        "run_id": str(row.get("run_id") or row.get("trace_id")),
        "kind": "tool",
        "span_kind": "tool",
        "name": str(row.get("tool_name") or "unknown"),
        "status": str(row.get("status") or "error"),
        "started_at": iso_value(started_at),
        "ended_at": iso_value(created_at),
        "duration_ms": duration_ms,
        "ttft_ms": None,
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "model_name": "",
        "prompt_version": "",
        "arguments": row.get("arguments"),
        "token_usage": row.get("token_usage"),
        "result_ref": row.get("result_ref"),
        "source_scope": row.get("source_scope"),
        "attributes": {},
        "error": row.get("error"),
    }


def _feedback_row(row: dict[str, Any]) -> dict[str, Any]:
    """统一反馈结构，保证管理页和聊天页读取同一字段集合。"""
    return {
        "id": str(row.get("id")),
        "user_id": str(row.get("user_id") or ""),
        "run_id": str(row.get("run_id") or ""),
        "thread_id": str(row.get("thread_id") or ""),
        "message_id": str(row.get("message_id") or ""),
        "rating": int(row.get("rating") or 0),
        "reasons": list(row.get("reasons") or []),
        "comment": str(row.get("comment") or ""),
        "created_at": iso_value(row.get("created_at")),
        "updated_at": iso_value(row.get("updated_at")),
    }


class ObservabilityStore:
    """运行观测、反馈与 Bad Case 的唯一数据库访问入口。"""

    def __init__(self, pool: AsyncConnectionPool):
        """复用应用连接池，所有查询显式限定 ai schema。"""
        self.pool = pool

    async def summary(self, start: datetime, end: datetime) -> dict[str, Any]:
        """读取时间范围内的运行、span、工具与反馈并返回聚合指标。"""
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, user_id, thread_id, status, stop_reason, duration_ms,
                       created_at, finished_at
                FROM ai.runs
                WHERE created_at >= %s AND created_at <= %s
                """,
                (start, end),
            )
            runs = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT s.run_id, s.span_kind, s.name, s.status, s.started_at,
                       s.duration_ms, s.ttft_ms, s.input_tokens, s.output_tokens,
                       s.total_tokens, s.model_name
                FROM ai.spans s
                JOIN ai.runs r ON r.id = s.run_id
                WHERE r.created_at >= %s AND r.created_at <= %s
                """,
                (start, end),
            )
            spans = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT COALESCE(t.run_id, t.trace_id) AS run_id, t.tool_name, t.status,
                       t.duration_ms
                FROM ai.tool_traces t
                JOIN ai.runs r ON r.id = COALESCE(t.run_id, t.trace_id)
                WHERE r.created_at >= %s AND r.created_at <= %s
                """,
                (start, end),
            )
            tools = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT rating, reasons
                FROM ai.feedback
                WHERE updated_at >= %s AND updated_at <= %s
                """,
                (start, end),
            )
            feedback = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT target, count(*)::integer AS count
                FROM ai.bad_cases
                WHERE created_at >= %s AND created_at <= %s
                GROUP BY target
                """,
                (start, end),
            )
            bad_case_counts = {
                str(row["target"]): int(row["count"] or 0)
                for row in await cursor.fetchall()
            }
        metrics = aggregate_metrics(runs, spans, tools, feedback, bad_case_counts)
        return {
            "range": {"from": start.isoformat(), "to": end.isoformat()},
            **metrics,
        }

    async def list_runs(
        self,
        *,
        start: datetime,
        end: datetime,
        status: str = "",
        stop_reason: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """按状态、日期与停止原因分页查询运行，并附带反馈和 token 汇总。"""
        safe_page = max(1, page)
        safe_size = max(1, min(page_size, 100))
        clauses = ["r.created_at >= %s", "r.created_at <= %s"]
        params: list[Any] = [start, end]
        if status:
            clauses.append("r.status = %s")
            params.append(status)
        if stop_reason:
            clauses.append("r.stop_reason = %s")
            params.append(stop_reason)
        where_sql = " AND ".join(clauses)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                f"SELECT count(*)::integer AS total FROM ai.runs r WHERE {where_sql}",
                params,
            )
            total_row = await cursor.fetchone()
            total = int((total_row or {}).get("total") or 0)
            cursor = await connection.execute(
                f"""
                SELECT r.id, r.user_id, r.thread_id, r.conversation_id, r.title,
                       r.status, r.stop_reason, r.error, r.metadata, r.duration_ms,
                       r.created_at, r.finished_at, r.updated_at,
                       COALESCE((
                           SELECT sum(COALESCE(
                               s.total_tokens,
                               COALESCE(s.input_tokens, 0) + COALESCE(s.output_tokens, 0)
                           ))
                           FROM ai.spans s
                           WHERE s.run_id = r.id AND s.span_kind = 'model'
                       ), 0)::bigint AS token_total,
                       (
                           SELECT count(*) FROM ai.spans s WHERE s.run_id = r.id
                       )::integer AS span_count,
                       (
                           SELECT count(*) FROM ai.tool_traces t
                           WHERE COALESCE(t.run_id, t.trace_id) = r.id
                       )::integer AS tool_call_count
                FROM ai.runs r
                WHERE {where_sql}
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT %s OFFSET %s
                """,
                [*params, safe_size, (safe_page - 1) * safe_size],
            )
            run_rows = [dict(row) for row in await cursor.fetchall()]
            run_ids = [row["id"] for row in run_rows]
            feedback_by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
            bad_cases_by_run: dict[str, list[str]] = defaultdict(list)
            if run_ids:
                cursor = await connection.execute(
                    """
                    SELECT run_id, rating, updated_at
                    FROM ai.feedback
                    WHERE run_id = ANY(%s)
                    ORDER BY updated_at DESC
                    """,
                    (run_ids,),
                )
                for row in await cursor.fetchall():
                    feedback_by_run[str(row["run_id"])].append(dict(row))
                cursor = await connection.execute(
                    """
                    SELECT run_id, target
                    FROM ai.bad_cases
                    WHERE run_id = ANY(%s)
                    ORDER BY created_at DESC
                    """,
                    (run_ids,),
                )
                for row in await cursor.fetchall():
                    bad_cases_by_run[str(row["run_id"])].append(str(row["target"]))
        items = []
        for row in run_rows:
            item = _run_row(row)
            feedback_rows = feedback_by_run.get(item["id"], [])
            latest = feedback_rows[0] if feedback_rows else None
            item["feedback"] = {
                "likes": sum(1 for entry in feedback_rows if int(entry["rating"]) == 1),
                "dislikes": sum(
                    1 for entry in feedback_rows if int(entry["rating"]) == -1
                ),
                "latest_rating": int(latest["rating"]) if latest else None,
                "latest_updated_at": iso_value(latest["updated_at"]) if latest else "",
            }
            item["bad_case_targets"] = bad_cases_by_run.get(item["id"], [])
            items.append(item)
        return {
            "items": items,
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
        }

    async def run_detail(self, run_id: str) -> dict[str, Any] | None:
        """返回单次运行的消息摘要、合并时间线、错误与关联反馈。"""
        try:
            run_uuid = UUID(run_id)
        except (TypeError, ValueError):
            return None
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT id, user_id, thread_id, conversation_id, title, status,
                       stop_reason, error, metadata, duration_ms, created_at,
                       finished_at, updated_at
                FROM ai.runs
                WHERE id = %s
                """,
                (run_uuid,),
            )
            run_row = await cursor.fetchone()
            if not run_row:
                return None
            cursor = await connection.execute(
                """
                SELECT id, run_id, span_kind, name, status, started_at, ended_at,
                       duration_ms, ttft_ms, input_tokens, output_tokens,
                       total_tokens, model_name, prompt_version, attributes, error
                FROM ai.spans
                WHERE run_id = %s
                ORDER BY started_at ASC, created_at ASC
                """,
                (run_uuid,),
            )
            spans = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT id, COALESCE(run_id, trace_id) AS run_id, tool_name,
                       arguments, status, duration_ms, token_usage, error,
                       result_ref, source_scope, observed_at, created_at
                FROM ai.tool_traces
                WHERE COALESCE(run_id, trace_id) = %s
                ORDER BY created_at ASC
                """,
                (run_uuid,),
            )
            tools = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT id, user_id, run_id, thread_id, message_id, rating, reasons,
                       comment, created_at, updated_at
                FROM ai.feedback
                WHERE run_id = %s
                ORDER BY updated_at DESC
                """,
                (run_uuid,),
            )
            feedback = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT id, run_id, feedback_id, target, status, note, candidate,
                       created_by, created_at, updated_at
                FROM ai.bad_cases
                WHERE run_id = %s
                ORDER BY created_at DESC
                """,
                (run_uuid,),
            )
            bad_cases = [dict(row) for row in await cursor.fetchall()]
        run = _run_row(run_row)
        metadata = run["metadata"]
        messages = [
            {
                "role": "user",
                "content": str(metadata.get("question") or run["title"]),
            },
            {
                "role": "assistant",
                "content": str(metadata.get("answer") or ""),
            },
        ]
        timeline = sorted(
            [
                *[_span_row(row) for row in spans],
                *[_tool_timeline_row(row) for row in tools],
            ],
            key=lambda item: (str(item.get("started_at") or ""), str(item.get("id") or "")),
        )
        # 详情查询没有列表页的聚合子查询，这里按实际时间线回填统计字段，避免兼容旧运行缺列。
        run["token_total"] = sum(
            int(item.get("total_tokens") or 0)
            for item in timeline
            if item.get("span_kind") == "model"
        )
        run["span_count"] = len(spans)
        run["tool_call_count"] = len(tools)
        errors = []
        if run.get("error"):
            errors.append({"scope": "run", "code": "run_error", "error": run["error"]})
        for item in timeline:
            if item.get("error"):
                errors.append(
                    {
                        "scope": item.get("kind"),
                        "name": item.get("name"),
                        "status": item.get("status"),
                        "error": item["error"],
                    }
                )
        return {
            "run": run,
            "messages": messages,
            "timeline": timeline,
            "errors": errors,
            "feedback": [_feedback_row(row) for row in feedback],
            "bad_cases": [
                {
                    "id": str(row["id"]),
                    "run_id": str(row["run_id"]),
                    "feedback_id": str(row["feedback_id"]) if row.get("feedback_id") else "",
                    "target": str(row["target"]),
                    "status": str(row["status"]),
                    "note": str(row["note"] or ""),
                    "candidate": row.get("candidate") or {},
                    "created_by": str(row.get("created_by") or ""),
                    "created_at": iso_value(row.get("created_at")),
                    "updated_at": iso_value(row.get("updated_at")),
                }
                for row in bad_cases
            ],
        }

    async def list_my_feedback(
        self, user_id: str, thread_id: str = ""
    ) -> list[dict[str, Any]]:
        """读取当前用户自己的反馈，可按会话线程过滤。"""
        clauses = ["user_id = %s"]
        params: list[Any] = [user_id]
        if thread_id:
            clauses.append("thread_id = %s")
            params.append(thread_id)
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                f"""
                SELECT id, user_id, run_id, thread_id, message_id, rating, reasons,
                       comment, created_at, updated_at
                FROM ai.feedback
                WHERE {' AND '.join(clauses)}
                ORDER BY updated_at DESC
                """,
                params,
            )
            rows = await cursor.fetchall()
        return [_feedback_row(dict(row)) for row in rows]

    async def upsert_feedback(
        self, user_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """按用户与消息唯一键新增或修改反馈，禁止关联他人运行。"""
        run_uuid: UUID | None = None
        thread_id = str(payload.get("thread_id") or "")
        raw_run_id = payload.get("run_id")
        async with self.pool.connection() as connection:
            if raw_run_id:
                try:
                    candidate_uuid = UUID(str(raw_run_id))
                except (TypeError, ValueError):
                    candidate_uuid = None
                if candidate_uuid is not None:
                    cursor = await connection.execute(
                        """
                        SELECT user_id, thread_id
                        FROM ai.runs
                        WHERE id = %s
                        """,
                        (candidate_uuid,),
                    )
                    run_row = await cursor.fetchone()
                    if run_row:
                        owner = str(run_row.get("user_id") or "")
                        if owner and owner != user_id:
                            raise PermissionError("不能关联其他账号的运行记录")
                        run_uuid = candidate_uuid
                        thread_id = thread_id or str(run_row.get("thread_id") or "")
            cursor = await connection.execute(
                """
                INSERT INTO ai.feedback
                    (id, user_id, run_id, thread_id, message_id, rating,
                     reasons, comment)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, message_id) DO UPDATE
                SET rating = EXCLUDED.rating,
                    reasons = EXCLUDED.reasons,
                    comment = EXCLUDED.comment,
                    thread_id = CASE
                        WHEN EXCLUDED.thread_id <> '' THEN EXCLUDED.thread_id
                        ELSE ai.feedback.thread_id
                    END,
                    run_id = COALESCE(EXCLUDED.run_id, ai.feedback.run_id),
                    updated_at = now()
                RETURNING id, user_id, run_id, thread_id, message_id, rating,
                          reasons, comment, created_at, updated_at
                """,
                (
                    uuid4(),
                    user_id,
                    run_uuid,
                    thread_id,
                    str(payload["message_id"]),
                    int(payload["rating"]),
                    list(payload.get("reasons") or []),
                    str(payload.get("comment") or ""),
                ),
            )
            row = await cursor.fetchone()
        return _feedback_row(dict(row))

    async def delete_feedback(self, user_id: str, message_id: str) -> bool:
        """撤销当前用户对指定消息的反馈，删除不影响他人记录。"""
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                DELETE FROM ai.feedback
                WHERE user_id = %s AND message_id = %s
                RETURNING id
                """,
                (user_id, message_id),
            )
            deleted = await cursor.fetchone()
        return bool(deleted)

    async def list_bad_cases(
        self,
        *,
        target: str = "",
        ids: list[str] | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """查询 Bad Case 候选，可筛选目标评测集或指定候选 ID。"""
        clauses: list[str] = []
        params: list[Any] = []
        if target:
            clauses.append("bc.target = %s")
            params.append(target)
        if ids:
            parsed_ids: list[UUID] = []
            for value in ids:
                try:
                    parsed_ids.append(UUID(str(value)))
                except (TypeError, ValueError):
                    continue
            if parsed_ids:
                clauses.append("bc.id = ANY(%s)")
                params.append(parsed_ids)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                f"""
                SELECT bc.id, bc.run_id, bc.feedback_id, bc.target, bc.status,
                       bc.note, bc.candidate, bc.created_by, bc.created_at,
                       bc.updated_at, r.title, r.metadata, r.thread_id, r.user_id,
                       f.rating AS feedback_rating, f.reasons AS feedback_reasons,
                       f.comment AS feedback_comment
                FROM ai.bad_cases bc
                JOIN ai.runs r ON r.id = bc.run_id
                LEFT JOIN ai.feedback f ON f.id = bc.feedback_id
                {where_sql}
                ORDER BY bc.created_at DESC
                LIMIT %s
                """,
                [*params, max(1, min(limit, 500))],
            )
            rows = await cursor.fetchall()
        result = []
        for row in rows:
            metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
            result.append(
                {
                    "id": str(row["id"]),
                    "run_id": str(row["run_id"]),
                    "feedback_id": str(row["feedback_id"]) if row.get("feedback_id") else "",
                    "target": str(row["target"]),
                    "status": str(row["status"]),
                    "note": str(row["note"] or ""),
                    "candidate": row.get("candidate") or {},
                    "created_by": str(row.get("created_by") or ""),
                    "created_at": iso_value(row.get("created_at")),
                    "updated_at": iso_value(row.get("updated_at")),
                    "question": str(metadata.get("question") or row.get("title") or ""),
                    "answer": str(metadata.get("answer") or ""),
                    "thread_id": str(row.get("thread_id") or ""),
                    "user_id": str(row.get("user_id") or ""),
                    "feedback_rating": int(row.get("feedback_rating") or 0),
                    "feedback_reasons": list(row.get("feedback_reasons") or []),
                    "feedback_comment": str(row.get("feedback_comment") or ""),
                }
            )
        return result

    async def mark_bad_case(
        self,
        run_id: str,
        actor_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        """标记或更新运行对应的 Bad Case 候选，同一运行同一目标保持唯一。"""
        try:
            run_uuid = UUID(run_id)
        except (TypeError, ValueError):
            return None
        target = str(payload.get("target") or "agent")
        if target not in {"agent", "rag"}:
            raise ValueError("Bad Case 目标必须是 agent 或 rag")
        candidate: dict[str, Any]
        if target == "agent":
            candidate = {
                "expected_tools": list(payload.get("expected_tools") or []),
                "expect": dict(payload.get("expect") or {}),
            }
        else:
            candidate = {
                "category": str(payload.get("category") or "single_turn"),
                "gold": list(payload.get("gold") or []),
                "reference_answer": str(payload.get("reference_answer") or ""),
            }
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT id FROM ai.runs WHERE id = %s",
                (run_uuid,),
            )
            if not await cursor.fetchone():
                return None
            cursor = await connection.execute(
                """
                SELECT id FROM ai.feedback
                WHERE run_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (run_uuid,),
            )
            feedback_row = await cursor.fetchone()
            cursor = await connection.execute(
                """
                INSERT INTO ai.bad_cases
                    (id, run_id, feedback_id, target, status, note, candidate, created_by)
                VALUES (%s, %s, %s, %s, 'candidate', %s, %s, %s)
                ON CONFLICT (run_id, target) DO UPDATE
                SET feedback_id = COALESCE(EXCLUDED.feedback_id, ai.bad_cases.feedback_id),
                    note = EXCLUDED.note,
                    candidate = EXCLUDED.candidate,
                    created_by = EXCLUDED.created_by,
                    status = 'candidate',
                    updated_at = now()
                RETURNING id, run_id, feedback_id, target, status, note, candidate,
                          created_by, created_at, updated_at
                """,
                (
                    uuid4(),
                    run_uuid,
                    feedback_row["id"] if feedback_row else None,
                    target,
                    str(payload.get("note") or "")[:2000],
                    Jsonb(candidate),
                    actor_id,
                ),
            )
            row = await cursor.fetchone()
        return {
            "id": str(row["id"]),
            "run_id": str(row["run_id"]),
            "feedback_id": str(row["feedback_id"]) if row.get("feedback_id") else "",
            "target": str(row["target"]),
            "status": str(row["status"]),
            "note": str(row["note"] or ""),
            "candidate": row.get("candidate") or {},
            "created_by": str(row.get("created_by") or ""),
            "created_at": iso_value(row.get("created_at")),
            "updated_at": iso_value(row.get("updated_at")),
        }

    async def delete_bad_case(self, case_id: str) -> bool:
        """删除候选标记，不影响原运行和用户反馈。"""
        try:
            case_uuid = UUID(case_id)
        except (TypeError, ValueError):
            return False
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "DELETE FROM ai.bad_cases WHERE id = %s RETURNING id",
                (case_uuid,),
            )
            deleted = await cursor.fetchone()
        return bool(deleted)


def build_bad_case_export_yaml(
    cases: list[dict[str, Any]], target: str
) -> str:
    """生成与现有 cases.yaml / rag_queries.yaml 风格一致的候选 YAML。"""
    if target not in {"agent", "rag"}:
        raise ValueError("导出目标必须是 agent 或 rag")
    def candidate_id(case: dict[str, Any]) -> str:
        """生成稳定的 Bad Case 候选号，便于人工回查运行与候选表。"""
        return (
            f"badcase-{str(case.get('run_id') or '')[:8]}-"
            f"{str(case.get('id') or '')[:8]}"
        )

    if target == "agent":
        entries = []
        for case in cases:
            candidate = case.get("candidate") or {}
            entries.append(
                {
                    "id": candidate_id(case),
                    "input": str(case.get("question") or ""),
                    "expected_tools": list(candidate.get("expected_tools") or []),
                    "expect": dict(candidate.get("expect") or {}),
                    "source_run_id": str(case.get("run_id") or ""),
                    "feedback_reasons": list(case.get("feedback_reasons") or []),
                    "note": str(case.get("note") or ""),
                }
            )
        payload = {"cases": entries}
        header = (
            "# 由 AI 运行观测页导出的 Agent Bad Case 候选。\n"
            "# 纳入正式 cases.yaml 前需补充 expected_tools 与 expect，并人工核对答案。\n"
        )
    else:
        entries = []
        for case in cases:
            candidate = case.get("candidate") or {}
            entries.append(
                {
                    "id": candidate_id(case),
                    "category": str(candidate.get("category") or "single_turn"),
                    "query": str(case.get("question") or ""),
                    "gold": list(candidate.get("gold") or []),
                    "reference_answer": str(candidate.get("reference_answer") or ""),
                    "source_run_id": str(case.get("run_id") or ""),
                    "note": str(case.get("note") or ""),
                }
            )
        payload = {"queries": entries}
        header = (
            "# 由 AI 运行观测页导出的 RAG Bad Case 候选。\n"
            "# 纳入正式 rag_queries.yaml 前需补充 gold 标注与 reference_answer，并人工核对。\n"
        )
    body = yaml.safe_dump(
        payload,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    return header + body
