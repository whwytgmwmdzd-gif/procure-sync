"""查询改写：多轮指代消解与多查询扩展，失败时静默回退原始问题。"""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field

import httpx

from app.config import Settings
from app.llm import get_adapter
from app.schemas.api import ChatMessage

logger = logging.getLogger(__name__)

# 模型经常把 JSON 包在 Markdown 代码块里，先剥离围栏再定位花括号。
JSON_FENCE_PATTERN = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
# 单条检索式的长度上限，防止模型把整段回答塞回查询。
MAX_QUERY_CHARS = 200
# 历史消息单条长度上限，避免把超长工具结果重复送给改写模型。
MAX_HISTORY_CHARS = 400

# 提示词只负责消解指代和扩展检索式，不回答业务问题也不引入新事实。
# 模型容易把多轮问题直接回答成制度条款，因此用明确禁令和少样本锁定输出格式。
REWRITE_PROMPT = (
    "你是检索查询改写器，不是问答助手。你的唯一任务是改写检索式，\n"
    "禁止回答业务问题，禁止给出金额、期限、审批层级、供应商等答案。\n"
    "要求：\n"
    "1. 结合最近对话，把“它、那家、上述、这个金额”等指代消解为独立问题。\n"
    "2. 生成 2 到 3 条适合向量检索的短检索式，覆盖同义词、制度名称和型号。\n"
    "3. 只输出 JSON，不要输出解释、Markdown 或代码块。\n"
    "4. 不要编造对话中没有出现的主体、金额、单号或供应商名称。\n"
    '输出结构：{"resolved_query": "独立问题", "queries": ["检索式1", "检索式2"]}\n'
    "示例一：\n"
    "用户：我们准备单一来源采购一台设备，需要公示吗？\n"
    '输出：{"resolved_query": "单一来源采购需要公示吗", '
    '"queries": ["单一来源采购 公示 工作日", "唯一供应商 采购 公示要求"]}\n'
    "示例二：\n"
    "用户：那它需要几名专家论证？\n"
    '输出：{"resolved_query": "单一来源采购需要几名专家论证", '
    '"queries": ["单一来源 专家论证 人数", "唯一性论证 专家 人数"]}'
)


@dataclass
class RewriteResult:
    """一次查询改写的输出，保留原始问题与失败原因便于日志排查。"""

    # 用户本轮原始问题，回退时直接使用。
    original: str
    # 指代消解后的独立问题；回退时等于原始问题。
    resolved: str
    # 去重后的检索式列表，至少包含 resolved 对应的查询。
    queries: list[str] = field(default_factory=list)
    # 是否真正调用了模型；False 表示开关关闭、未配置或失败回退。
    used_llm: bool = False
    # 实际使用的模型标识，仅用于评测报告与日志。
    model: str = ""
    # 失败原因；成功时为空字符串。
    error: str = ""
    # 改写耗时，单位毫秒，评测脚本会汇总该值。
    elapsed_ms: int = 0


def normalize_query(text: str) -> str:
    """压缩空白并截断过长查询，保证同义检索式可以稳定去重。"""
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return value[:MAX_QUERY_CHARS]


def dedupe_queries(queries: list[str], limit: int) -> list[str]:
    """按规范化文本去重并保留首次出现顺序，避免重复检索同一问题。"""
    seen: set[str] = set()
    result: list[str] = []
    for item in queries:
        value = normalize_query(item)
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
        if len(result) >= limit:
            break
    return result


def extract_json_object(text: str) -> dict:
    """从模型输出中取出首个完整 JSON 对象，容忍代码围栏和前后解释文字。"""
    cleaned = JSON_FENCE_PATTERN.sub("", str(text or "")).strip()
    decoder = json.JSONDecoder()
    start = cleaned.find("{")
    while start >= 0:
        try:
            # raw_decode 只消费第一个完整对象，模型追加解释或第二个对象也能解析。
            data, _ = decoder.raw_decode(cleaned[start:])
        except ValueError:
            start = cleaned.find("{", start + 1)
            continue
        if isinstance(data, dict):
            return data
        start = cleaned.find("{", start + 1)
    raise ValueError("模型输出中没有 JSON 对象")


def parse_rewrite_payload(payload: str, original: str, limit: int) -> RewriteResult:
    """解析模型 JSON；缺少主问题或检索式非法时抛出 ValueError 供上层回退。"""
    data = extract_json_object(payload)
    resolved = normalize_query(
        data.get("resolved_query")
        or data.get("resolved")
        or data.get("query")
        or ""
    )
    raw_queries = data.get("queries")
    queries = raw_queries if isinstance(raw_queries, list) else []
    candidates = [resolved, *[str(item) for item in queries if isinstance(item, str)]]
    deduped = dedupe_queries(candidates, limit)
    if not deduped:
        raise ValueError("模型没有给出可用检索式")
    return RewriteResult(
        original=original,
        resolved=resolved or deduped[0],
        queries=deduped,
        used_llm=True,
    )


def fallback_result(query: str, error: str, model: str = "") -> RewriteResult:
    """构造与原始检索完全一致的回退结果，调用方无需分支处理。"""
    original = normalize_query(query)
    return RewriteResult(
        original=original,
        resolved=original,
        queries=[original] if original else [],
        used_llm=False,
        model=model,
        error=error,
    )


def build_rewrite_messages(
    query: str,
    history: list[ChatMessage] | None,
    max_history: int,
) -> list[dict]:
    """组装系统提示与最近对话，最后一条用户消息保持当前原始问题。"""
    systems = [{"role": "system", "content": REWRITE_PROMPT}]
    rows: list[dict] = []
    for message in list(history or [])[-max_history:] if max_history else []:
        # 只保留用户与助手文本，工具回执等元数据不参与指代消解。
        if message.role not in {"user", "assistant"}:
            continue
        content = str(message.content or "").strip()[:MAX_HISTORY_CHARS]
        if content:
            rows.append({"role": message.role, "content": content})
    rows.append(
        {
            "role": "user",
            "content": f"待改写的最新用户问题（只输出 JSON，不要回答）：\n{normalize_query(query)}",
        }
    )
    return [*systems, *rows]


def _strip_current_query(
    history: list[ChatMessage] | None,
    query: str,
) -> list[ChatMessage]:
    """去掉与当前问题重复的末尾用户消息，避免模型把当前问题当成历史。"""
    rows = list(history or [])
    if (
        rows
        and rows[-1].role == "user"
        and normalize_query(rows[-1].content) == normalize_query(query)
    ):
        return rows[:-1]
    return rows


async def rewrite_query(
    query: str,
    history: list[ChatMessage] | None,
    settings: Settings,
    http: httpx.AsyncClient | None,
    adapter=None,
) -> RewriteResult:
    """调用现有 OpenAI 兼容模型改写查询；任何异常都静默回退原始问题。"""
    started = time.perf_counter()
    original = normalize_query(query)
    if not settings.query_rewrite_enabled:
        return fallback_result(original, "rewrite_disabled")
    if not settings.llm_configured or http is None:
        result = fallback_result(original, "llm_not_configured", settings.llm_model)
        result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        return result

    # 当前用户消息已在外层截取，历史只保留真正发生在之前的轮次。
    prior = _strip_current_query(history, original)
    messages = build_rewrite_messages(
        original,
        prior,
        settings.query_rewrite_history_messages,
    )
    try:
        async with asyncio.timeout(settings.query_rewrite_timeout_seconds):
            raw = await (adapter or get_adapter(settings.llm_provider)).complete_chat(
                settings,
                http,
                messages,
                time.monotonic() + settings.query_rewrite_timeout_seconds,
            )
        result = parse_rewrite_payload(
            raw,
            original,
            settings.query_rewrite_max_queries,
        )
        result.model = settings.llm_model
        result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "查询改写完成：original=%s resolved=%s queries=%d elapsed_ms=%d",
            original,
            result.resolved,
            len(result.queries),
            result.elapsed_ms,
        )
        return result
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        # 改写只是召回增强，失败不能影响主问答，因此只记日志并使用原问题。
        result = fallback_result(original, f"{type(error).__name__}: {error}", settings.llm_model)
        result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.warning(
            "查询改写失败，回退原始问题：original=%s error=%s elapsed_ms=%d",
            original,
            result.error,
            result.elapsed_ms,
        )
        return result
