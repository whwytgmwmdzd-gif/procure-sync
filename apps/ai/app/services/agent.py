"""手写 ReAct Agent：流式模型调用、工具回填、护栏与无密钥演示模式。"""

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
from psycopg_pool import AsyncConnectionPool

from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.business_api import BusinessAPI
from app.services.confirmations import ConfirmationStore
from app.services.rag import build_messages
from app.tools.handlers import HANDLERS, ToolContext
from app.tools.registry import build_registry, openai_schema
from app.tools.runtime import ToolRuntime

logger = logging.getLogger(__name__)

# SSE 事件采用 (event, payload) 二元组，路由层只负责编码。
AgentEvent = tuple[str, dict[str, Any]]

# 从自然语言中提取单号的固定格式，与后端 createDocumentNo 保持一致。
REQUEST_NO_PATTERN = re.compile(r"PR-\d{14}-\d{3}")
# UUID 用于演示直接按物料 ID 建单的失败路径。
UUID_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
# 物料名出现在“库存/结存/还有多少”之前是最常见的说法。
MATERIAL_BEFORE_PATTERN = re.compile(
    r"([\u4e00-\u9fa5A-Za-z0-9]{2,12}?)(?:的)?(?:库存|结存|还有多少|还剩|剩余)"
)
QUANTITY_PATTERN = re.compile(r"(?:数量|需要|申请)\s*([0-9]+(?:\.[0-9]+)?)")

# 过滤口语中没有信息量的候选词，避免把“查一下”当成物料名。
MATERIAL_STOPWORDS = {
    "查一下",
    "查询",
    "一下",
    "看看",
    "帮我",
    "请",
    "还剩",
    "还有",
    "多少",
    "库存",
    "结存",
    "的",
    "是否",
    "够吗",
    "够不够",
    "低于",
    "安全线",
    "安全库存",
    "怎么样",
}


class AgentUpstreamError(Exception):
    """模型服务不可用或返回非法数据时使用的稳定错误。"""

    def __init__(self, code: str, message: str):
        """错误码进入 SSE，message 可直接展示。"""
        super().__init__(message)
        self.code = code
        self.message = message


def event(event_name: str, **payload: Any) -> AgentEvent:
    """构造一个具名 SSE 事件。"""
    return event_name, payload


def _last_user_query(messages: list[ChatMessage]) -> str:
    """取最后一条用户消息作为检索和 mock 规则的输入。"""
    return next((message.content for message in reversed(messages) if message.role == "user"), "")


def _extract_material_name(query: str) -> str | None:
    """从自然语言中猜物料名，猜不到时返回 None 表示查全部。"""
    for match in MATERIAL_BEFORE_PATTERN.finditer(query):
        candidate = match.group(1).strip()
        # 去掉“的钢材”之类的前缀助词。
        candidate = re.sub(r"^(的|帮我|请|查一下|查询|看看)", "", candidate)
        if candidate and candidate not in MATERIAL_STOPWORDS:
            return candidate
    return None


def _extract_supplier_keyword(query: str) -> str | None:
    """从“找华北供应商”中提取关键字，纯“供应商”查询不附加筛选。"""
    match = re.search(r"([\u4e00-\u9fa5A-Za-z0-9]{2,12})供应商", query)
    if not match:
        return None
    candidate = re.sub(r"^(查找|查询|列出|看看|找|的|全部)", "", match.group(1))
    return candidate if candidate and candidate not in {"列出", "查询"} else None


def _extract_quantity(query: str) -> float | None:
    """提取“数量 50”之类的数字，用于构造缺参数的演示调用。"""
    match = QUANTITY_PATTERN.search(query)
    return float(match.group(1)) if match else None


async def stream_agent(
    settings: Settings,
    http: httpx.AsyncClient,
    pool: AsyncConnectionPool,
    confirmations: ConfirmationStore,
    messages: list[ChatMessage],
    hits: list[dict[str, Any]],
    authorization: str,
    business: Any = None,
    deadline: float | None = None,
) -> AsyncIterator[AgentEvent]:
    """按配置选择真实模型或确定性 mock，并统一产出流式事件。"""
    deadline = deadline or time.monotonic() + settings.agent_timeout_seconds
    runtime = ToolRuntime(
        build_registry(HANDLERS, settings.tool_timeout_seconds),
        confirmations,
        pool,
    )
    context = ToolContext(business or BusinessAPI(http, settings.api_base_url), authorization)
    if not settings.llm_configured:
        yield event(
            "warning", message="未配置 AI_LLM_API_KEY，已启用关键词演示 Agent，不会调用外部模型。"
        )
        async for item in _mock_agent(
            settings, runtime, context, _last_user_query(messages), deadline
        ):
            yield item
        return
    async for item in _react_agent(settings, http, runtime, context, messages, hits, deadline):
        yield item


async def _react_agent(
    settings: Settings,
    http: httpx.AsyncClient,
    runtime: ToolRuntime,
    context: ToolContext,
    messages: list[ChatMessage],
    hits: list[dict[str, Any]],
    deadline: float,
) -> AsyncIterator[AgentEvent]:
    """真实模型循环：流式回答、执行工具、把结果回填后继续。"""
    trace_id = str(uuid4())
    tool_schemas = [openai_schema(spec) for spec in runtime.registry.values()]
    chat_messages = build_messages(messages, hits, tool_enabled=True)
    tool_calls_used = 0
    timeout_notice = (
        f"本轮处理已达到 {settings.agent_timeout_seconds:.0f} 秒上限，"
        "请缩小问题范围后重试。"
    )

    while True:
        if time.monotonic() >= deadline:
            yield event("token", content=timeout_notice)
            return
        state: dict[str, Any] = {"content": "", "tool_calls": {}, "usage": None}
        remaining = max(deadline - time.monotonic(), 0.1)
        try:
            # 强制在整轮截止时间取消流式读取，模型持续吐字也不会突破 30 秒。
            async with asyncio.timeout(remaining):
                async for item in _stream_completion(
                    settings, http, chat_messages, tool_schemas, deadline, state
                ):
                    yield item
        except (TimeoutError, httpx.TimeoutException):
            yield event("token", content=timeout_notice)
            return
        except AgentUpstreamError as error:
            yield event("error", code=error.code, message=error.message)
            return

        calls = _collect_tool_calls(state["tool_calls"])
        if not calls:
            if not state["content"].strip():
                yield event("token", content="模型没有返回内容，请重试或补充问题。")
            return

        chat_messages.append(
            {
                "role": "assistant",
                "content": state["content"] or None,
                "tool_calls": calls,
            }
        )
        total_tokens = (state["usage"] or {}).get("total_tokens")
        for index, call in enumerate(calls):
            if tool_calls_used >= settings.agent_max_tool_calls:
                limit_notice = (
                    f"已达到本轮工具调用上限（{settings.agent_max_tool_calls} 次），"
                    "请补充信息后重试。"
                )
                yield event("token", content=limit_notice)
                return
            tool_calls_used += 1
            name = call["function"]["name"]
            spec = runtime.registry.get(name)
            arguments = _parse_arguments(call["function"]["arguments"])
            yield event(
                "tool_call",
                id=call["id"],
                name=name,
                display=spec.display if spec else name,
                arguments=arguments,
                read_only=spec.read_only if spec else True,
            )
            execution = await runtime.execute(
                name,
                arguments,
                context,
                trace_id,
                # 同一条助手消息产生多个调用时，把整次 usage 记在首个调用上。
                token_usage=total_tokens if index == 0 else None,
                deadline=deadline,
            )
            yield event(
                "tool_result",
                id=call["id"],
                name=name,
                display=spec.display if spec else name,
                ok=execution.result.get("ok", False),
                data=execution.result.get("data"),
                error=execution.result.get("error"),
                confirmation=execution.confirmation,
                status=execution.status,
                duration_ms=execution.duration_ms,
            )
            chat_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(execution.result, ensure_ascii=False),
                }
            )


async def _stream_completion(
    settings: Settings,
    http: httpx.AsyncClient,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    deadline: float,
    state: dict[str, Any],
) -> AsyncIterator[AgentEvent]:
    """调用兼容 OpenAI 的流式接口，解析文字增量与工具调用增量。"""
    remaining = max(deadline - time.monotonic(), 0.1)
    payload = {
        "model": settings.llm_model,
        "stream": True,
        "messages": messages,
        "tools": tools,
        "stream_options": {"include_usage": True},
    }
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
                if attempt == 0 and response.status_code == 400 and "stream_options" in body:
                    payload.pop("stream_options", None)
                    continue
                logger.warning("模型服务返回 HTTP %s", response.status_code)
                raise AgentUpstreamError(
                    "llm_unavailable", "模型服务调用失败，请检查模型配置、网络或额度。"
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
                    raise AgentUpstreamError("llm_unavailable", "模型服务返回错误，请稍后重试。")
                if isinstance(chunk, dict) and chunk.get("usage"):
                    state["usage"] = chunk["usage"]
                for choice in chunk.get("choices", []) if isinstance(chunk, dict) else []:
                    delta = choice.get("delta") or {}
                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        state["content"] += content
                        yield event("token", content=content)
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


def _collect_tool_calls(raw_calls: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """补齐缺失的调用 ID 并过滤空调用，保证回填结构合法。"""
    calls = []
    for index in sorted(raw_calls):
        call = raw_calls[index]
        if not call["function"]["name"]:
            continue
        if not call.get("id"):
            call["id"] = f"call_{uuid4().hex[:12]}"
        calls.append(call)
    return calls


def _parse_arguments(raw_arguments: str) -> Any:
    """解析模型给出的 JSON 参数；解析失败保留原文交给运行时给出中文错误。"""
    if not raw_arguments:
        return {}
    try:
        return json.loads(raw_arguments)
    except (TypeError, ValueError):
        return raw_arguments


async def _mock_agent(
    settings: Settings,
    runtime: ToolRuntime,
    context: ToolContext,
    query: str,
    deadline: float,
) -> AsyncIterator[AgentEvent]:
    """无密钥时的确定性规则 Agent，覆盖查询、草案和失败演示。"""
    trace_id = str(uuid4())
    text = query.strip()
    request_no = REQUEST_NO_PATTERN.search(text)
    supplier_intent = "供应商" in text
    stock_intent = any(
        keyword in text
        for keyword in ["库存", "结存", "安全库存", "低于安全线", "还剩", "还有多少"]
    )
    deficit = any(keyword in text for keyword in ["不够", "不足", "缺", "补货", "低于"])
    ask_only = any(
        keyword in text
        for keyword in ["够吗", "够不够", "充足", "需要建", "要不要建", "要不要申请"]
    )
    quantity = _extract_quantity(text)
    material_id = UUID_PATTERN.search(text)
    material_name = _extract_material_name(text)
    create_verb = any(keyword in text for keyword in ["建", "创建", "补货", "申请单", "采购申请"])
    create_intent = (
        create_verb
        and not request_no
        and not ask_only
        and (
            material_name is not None or material_id is not None or quantity is not None or deficit
        )
    )

    if request_no:
        holder: dict[str, Any] = {}
        async for item in _mock_tool(
            runtime,
            holder,
            "get_purchase_request_status",
            {"request_no": request_no.group(0)},
            context,
            trace_id,
            deadline,
        ):
            yield item
        async for item in _mock_result(holder["execution"]):
            yield item
        return

    if supplier_intent:
        holder = {}
        async for item in _mock_tool(
            runtime,
            holder,
            "list_suppliers",
            {"keyword": _extract_supplier_keyword(text)},
            context,
            trace_id,
            deadline,
        ):
            yield item
        async for item in _mock_result(holder["execution"]):
            yield item
        return

    if create_intent and material_name is None and material_id is None:
        # 只有数量、没有物料时故意让运行时校验失败，演示结构化错误。
        holder = {}
        async for item in _mock_tool(
            runtime,
            holder,
            "create_purchase_request_draft",
            {"items": [{"quantity": quantity}]} if quantity is not None else {},
            context,
            trace_id,
            deadline,
        ):
            yield item
        async for item in _mock_result(holder["execution"]):
            yield item
        return

    if material_id and create_intent:
        holder = {}
        async for item in _mock_tool(
            runtime,
            holder,
            "create_purchase_request_draft",
            {"items": [{"material_id": material_id.group(0), "quantity": quantity or 1}]},
            context,
            trace_id,
            deadline,
        ):
            yield item
        async for item in _mock_result(holder["execution"]):
            yield item
        return

    if stock_intent or create_intent:
        holder = {}
        async for item in _mock_tool(
            runtime,
            holder,
            "get_inventory",
            {"material_name": material_name},
            context,
            trace_id,
            deadline,
        ):
            yield item
        execution = holder["execution"]
        if not execution.result.get("ok"):
            message = (execution.result.get("error") or {}).get("message", "查询库存失败。")
            yield event("token", content=message)
            return
        items = (execution.result.get("data") or {}).get("items", [])
        if not create_intent:
            summary = _inventory_summary(items)
            if ask_only and items and not any(item.get("below_safety") for item in items):
                summary += "\n库存充足，不需要创建采购申请。"
            yield event("token", content=summary)
            return
        below = [item for item in items if item.get("below_safety")]
        if not below:
            yield event("token", content="当前库存充足，不需要创建采购申请。")
            return
        draft_items = [
            {
                "material_id": item["material_id"],
                "quantity": max(1.0, float(item.get("shortage") or 0)),
                "unit_price": 0,
                "remark": "AI 助手按安全库存缺口生成",
            }
            for item in below[:3]
        ]
        holder = {}
        async for item in _mock_tool(
            runtime,
            holder,
            "create_purchase_request_draft",
            {"items": draft_items},
            context,
            trace_id,
            deadline,
        ):
            yield item
        draft = holder["execution"]
        if draft.result.get("ok"):
            yield event(
                "token",
                content="库存低于安全线，已生成采购申请草案。请核对明细后点击“确认创建”，确认前不会写入系统。",
            )
        else:
            message = (draft.result.get("error") or {}).get("message", "生成草案失败。")
            yield event("token", content=message)
        return

    yield event(
        "token",
        content=(
            "当前未配置 AI_LLM_API_KEY，处于确定性演示模式。"
            "可以问我库存、供应商或申请单状态，例如“抗磨液压油库存还剩多少，不够的话帮我建一条采购申请”。"
        ),
    )


def _inventory_summary(items: list[dict[str, Any]]) -> str:
    """把库存结果拼成简短中文说明，mock 模式不依赖模型措辞。"""
    if not items:
        return "没有查询到物料库存。"
    lines = []
    for item in items[:10]:
        safety = item.get("safety_stock")
        safety_text = f"{safety:g}{item.get('unit') or ''}" if safety is not None else "未设置"
        balance = float(item.get("balance") or 0)
        unit = item.get("unit") or ""
        line = f"{item.get('name')}：结存 {balance:g}{unit}，安全库存 {safety_text}"
        if item.get("below_safety"):
            line += f"，低于安全线，缺 {float(item.get('shortage') or 0):g}"
        lines.append(line)
    return "库存情况：\n" + "\n".join(lines)


async def _mock_result(execution: Any) -> AsyncIterator[AgentEvent]:
    """把单个工具执行结果转成 token 文本，供 mock 模式复用。"""
    if not execution.result.get("ok"):
        message = (execution.result.get("error") or {}).get("message", "工具执行失败。")
        yield event("token", content=message)
        return
    data = execution.result.get("data") or {}
    if execution.tool_name == "list_suppliers":
        items = data.get("items", [])
        lines = [
            f"{item.get('name')}（{item.get('code')}，{item.get('status_label')}）"
            for item in items[:10]
        ]
        yield event(
            "token", content="供应商：\n" + "\n".join(lines) if lines else "没有查询到供应商。"
        )
        return
    if execution.tool_name == "get_purchase_request_status":
        yield event(
            "token",
            content=(
                f"采购申请 {data.get('request_no')} 当前状态：{data.get('status_label')}；"
                f"标题：{data.get('title')}；金额：{data.get('total_amount')}。"
            ),
        )
        return
    yield event("token", content=json.dumps(data, ensure_ascii=False))


async def _mock_tool(
    runtime: ToolRuntime,
    holder: dict[str, Any],
    name: str,
    arguments: dict[str, Any],
    context: ToolContext,
    trace_id: str,
    deadline: float,
) -> AsyncIterator[AgentEvent]:
    """mock 模式下复用同一套工具事件，保持前端展示与真实模型一致。"""
    spec = runtime.registry.get(name)
    call_id = f"call_{uuid4().hex[:12]}"
    yield event(
        "tool_call",
        id=call_id,
        name=name,
        display=spec.display if spec else name,
        arguments=arguments,
        read_only=spec.read_only if spec else True,
    )
    execution = await runtime.execute(name, arguments, context, trace_id, deadline=deadline)
    holder["execution"] = execution
    yield event(
        "tool_result",
        id=call_id,
        name=name,
        display=spec.display if spec else name,
        ok=execution.result.get("ok", False),
        data=execution.result.get("data"),
        error=execution.result.get("error"),
        confirmation=execution.confirmation,
        status=execution.status,
        duration_ms=execution.duration_ms,
    )
