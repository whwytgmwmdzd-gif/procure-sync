"""LangGraph 节点：准备上下文、模型决策、工具执行、人工确认与最终回答。"""

import asyncio
import json
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.types import interrupt

from app.agent.errors import AgentUpstreamError
from app.agent.events import emit, node_event
from app.agent.state import AgentState, GraphRuntime
from app.llm import get_adapter
from app.schemas.api import ChatMessage
from app.services.business_api import BusinessError
from app.services.confirmations import PendingWrite
from app.services.rag import build_messages
from app.services.tool_audit import ToolAuditStore, safe_record_audit
from app.services.traces import record_trace
from app.tools.handlers import REQUEST_STATUS_LABELS
from app.tools.registry import openai_schema

logger = logging.getLogger(__name__)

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
# 用户明确要求人工介入时无需再走模型决策，直接创建排队记录并挂起。
EXPLICIT_HANDOFF_PATTERN = re.compile(r"(转人工|人工客服|找人工|人工处理|投诉)")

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

# 转人工原因的中文说明，前端和 warning 使用同一套文案。
HANDOFF_REASON_LABELS = {
    "amount_threshold": "金额达到复核阈值",
    "price_missing": "明细缺少预计单价",
    "duplicate_material": "存在重复物料",
    "many_items": "明细项目较多",
    "large_quantity": "单条数量异常偏大",
}


def _runtime(config: RunnableConfig) -> GraphRuntime:
    """从运行时配置取回不参与检查点序列化的依赖。"""
    return config["configurable"]["runtime"]


def _optional_int(value: Any) -> int | None:
    """把供应商 usage 字段转为非负整数，缺失或非法值保持为空。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _record_model_span(
    runtime: GraphRuntime,
    *,
    model_name: str,
    call_index: int,
    started_at: datetime,
    started: float,
    first_token_at: float | None,
    collected: dict[str, Any],
    status: str = "ok",
    error: dict[str, Any] | None = None,
    tool_call_count: int = 0,
) -> None:
    """写入模型 span；采集异常只记日志，不能影响模型回答主流程。"""
    observer = getattr(runtime, "observer", None)
    if observer is None:
        return
    try:
        usage = collected.get("usage") if isinstance(collected.get("usage"), dict) else {}
        input_tokens = _optional_int(usage.get("prompt_tokens") or usage.get("input_tokens"))
        output_tokens = _optional_int(
            usage.get("completion_tokens") or usage.get("output_tokens")
        )
        total_tokens = _optional_int(usage.get("total_tokens"))
        if total_tokens is None and (input_tokens is not None or output_tokens is not None):
            total_tokens = (input_tokens or 0) + (output_tokens or 0)
        ttft_ms = (
            max(0, int((first_token_at - started) * 1000))
            if first_token_at is not None
            else None
        )
        observer.record_model(
            started_at=started_at,
            ended_at=datetime.now(UTC),
            model_name=model_name,
            status=status,
            ttft_ms=ttft_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            error=error,
            attributes={
                "call_index": call_index,
                "provider": runtime.settings.llm_provider,
                "tool_call_count": tool_call_count,
                **_skill_span_attributes(runtime),
            },
        )
    except Exception:
        logger.warning("模型观测采集失败：model=%s", model_name, exc_info=True)


def _skill_span_attributes(runtime: GraphRuntime) -> dict[str, Any]:
    """把当前技能标识与版本写入模型 span，未选择技能时不增加字段。"""
    skill = getattr(runtime, "skill", None)
    if skill is None:
        return {}
    return {"skill_id": skill.id, "skill_version": skill.version}


def _last_user_query(messages: list[ChatMessage]) -> str:
    """取最后一条用户消息作为检索和演示规则的输入。"""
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


def _parse_arguments(raw_arguments: Any) -> Any:
    """解析模型给出的 JSON 参数；解析失败保留原文交给运行时给出中文错误。"""
    if not raw_arguments:
        return {}
    try:
        return json.loads(raw_arguments)
    except (TypeError, ValueError):
        return raw_arguments


def _tool_fingerprint(name: str, arguments: Any) -> str:
    """生成工具调用的稳定指纹，用于识别模型重复请求同一工具同一参数。"""
    try:
        # 参数顺序不同不代表语义不同，统一按 key 排序后再序列化。
        canonical = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        canonical = repr(arguments)
    return f"{name}:{canonical}"


def handoff_reasons(preview: dict[str, Any], threshold: float) -> list[str]:
    """返回需要人工复核的结构化原因，避免只看金额漏掉缺价或异常大单。"""
    reasons: list[str] = []
    try:
        amount = float(preview.get("total_amount") or 0)
    except (TypeError, ValueError):
        amount = 0
    if threshold > 0 and amount >= threshold:
        reasons.append("amount_threshold")
    items = preview.get("items") if isinstance(preview.get("items"), list) else []
    # 没有单价时总额会按 0 计算，不能因为低于金额阈值就直接放行。
    if items and amount <= 0:
        reasons.append("price_missing")
    material_ids = [
        str(item.get("material_id"))
        for item in items
        if isinstance(item, dict) and item.get("material_id")
    ]
    if len(material_ids) != len(set(material_ids)):
        reasons.append("duplicate_material")
    if len(items) > 5:
        reasons.append("many_items")
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            quantity = float(item.get("quantity") or 0)
        except (TypeError, ValueError):
            quantity = 0
        if quantity > 1000:
            reasons.append("large_quantity")
            break
    return reasons


def _explicit_handoff_reason(query: str) -> str:
    """识别用户主动转人工或投诉；否定说法不触发，避免误挂起普通咨询。"""
    text = str(query or "").strip()
    match = EXPLICIT_HANDOFF_PATTERN.search(text)
    if not match:
        return ""
    prefix = text[max(0, match.start() - 6) : match.start()]
    if re.search(r"(不用|不要|无需|别|暂不)", prefix):
        return ""
    return "complaint" if "投诉" in match.group(0) else "user_request"


def needs_handoff(preview: dict[str, Any], threshold: float) -> bool:
    """兼容原有布尔判断；具体原因由 handoff_reasons 提供。"""
    return bool(handoff_reasons(preview, threshold))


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


def _mock_tool_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """构造与模型输出结构一致的演示工具调用。"""
    return {
        "id": f"call_{uuid4().hex[:12]}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def _inventory_summary(items: list[dict[str, Any]]) -> str:
    """把库存结果拼成简短中文说明，演示模式不依赖模型措辞。"""
    if not items:
        return "没有查询到物料库存。"
    lines = []
    for item in items[:10]:
        safety = item.get("safety_stock")
        safety_text = f"{safety:g}{item.get('unit') or ''}" if safety is not None else "未设置"
        balance = float(item.get("balance") or 0)
        unit = item.get("unit") or ""
        pending_inbound = float(item.get("pending_inbound") or 0)
        line = f"{item.get('name')}：结存 {balance:g}{unit}，安全库存 {safety_text}"
        if pending_inbound:
            line += f"，待入库 {pending_inbound:g}{unit}"
        suggested_purchase = item.get("suggested_purchase")
        if suggested_purchase is not None:
            if float(suggested_purchase) > 0:
                line += f"，建议申请 {float(suggested_purchase):g}{unit}"
            elif item.get("below_safety"):
                line += "，计入待入库后已覆盖安全线"
        elif item.get("below_safety"):
            line += f"，低于安全线，缺 {float(item.get('shortage') or 0):g}"
        lines.append(line)
    return "库存情况：\n" + "\n".join(lines)


def _mock_result_text(tool_name: str, data: dict[str, Any]) -> str:
    """把单个工具结果转换为演示模式最终文本。"""
    if tool_name == "list_suppliers":
        items = data.get("items", [])
        lines = [
            f"{item.get('name')}（{item.get('code')}，{item.get('status_label')}）"
            for item in items[:10]
        ]
        return "供应商：\n" + "\n".join(lines) if lines else "没有查询到供应商。"
    if tool_name == "get_purchase_request_status":
        return (
            f"采购申请 {data.get('request_no')} 当前状态：{data.get('status_label')}；"
            f"标题：{data.get('title')}；金额：{data.get('total_amount')}。"
        )
    return json.dumps(data, ensure_ascii=False)


def _error_message(result: dict[str, Any], fallback: str) -> str:
    """从工具结果中取出可读中文错误。"""
    return (result.get("error") or {}).get("message") or fallback


def _mock_intent(query: str) -> dict[str, Any]:
    """按现有演示规则解析用户意图，保持 20 条评估集行为不变。"""
    text = query.strip()
    request_no = REQUEST_NO_PATTERN.search(text)
    # 只有同时出现单号和明确动作词时才生成审批草案，普通“审批到哪了”仍是查询。
    approval_action = ""
    if request_no and "通过" in text and not any(mark in text for mark in ("吗", "？", "?")):
        approval_action = "approve"
    elif request_no and "驳回" in text and not any(mark in text for mark in ("吗", "？", "?")):
        approval_action = "reject"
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
            material_name is not None
            or material_id is not None
            or quantity is not None
            or deficit
        )
    )
    return {
        "text": text,
        "request_no": request_no,
        "approval_action": approval_action,
        "supplier_intent": supplier_intent,
        "stock_intent": stock_intent,
        "create_intent": create_intent,
        "ask_only": ask_only,
        "quantity": quantity,
        "material_id": material_id,
        "material_name": material_name,
    }


def _mock_decide(
    state: AgentState,
    runtime: GraphRuntime,
    writer: Any,
) -> dict[str, Any]:
    """无 Key 时的确定性决策，仍然走同一套图、工具与确认节点。"""
    query = state.get("query") or ""
    intent = _mock_intent(query)
    stage = int(state.get("mock_stage") or 0)
    text = intent["text"]

    if stage == 0:
        # 匿名访问不开放业务工具，直接提示登录，避免回放一串鉴权失败。
        wants_business = (
            intent["request_no"]
            or intent["supplier_intent"]
            or intent["stock_intent"]
            or intent["create_intent"]
        )
        if wants_business and not runtime.tool_context.permissions:
            content = "请先登录后再查询库存、供应商、审批待办或创建采购申请。"
            emit(writer, "token", {"content": content})
            return {
                "final_text": content,
                "answer_streamed": True,
                "mock_stage": stage + 1,
            }

        if intent["request_no"] and intent["approval_action"]:
            action = intent["approval_action"]
            return {
                "pending_tool_calls": [
                    _mock_tool_call(
                        "decide_purchase_request",
                        {
                            "request_no": intent["request_no"].group(0),
                            "action": action,
                            "comment": (
                                "按用户要求驳回"
                                if action == "reject"
                                else "按用户要求审批通过"
                            ),
                        },
                    )
                ],
                "mock_stage": stage + 1,
            }

        if intent["request_no"]:
            return {
                "pending_tool_calls": [
                    _mock_tool_call(
                        "get_purchase_request_status",
                        {"request_no": intent["request_no"].group(0)},
                    )
                ],
                "mock_stage": stage + 1,
            }

        if intent["supplier_intent"]:
            return {
                "pending_tool_calls": [
                    _mock_tool_call(
                        "list_suppliers", {"keyword": _extract_supplier_keyword(text)}
                    )
                ],
                "mock_stage": stage + 1,
            }

        if (
            intent["create_intent"]
            and intent["material_name"] is None
            and intent["material_id"] is None
        ):
            # 只有数量、没有物料时故意让运行时校验失败，演示结构化错误。
            arguments = (
                {"items": [{"quantity": intent["quantity"]}]}
                if intent["quantity"] is not None
                else {}
            )
            return {
                "pending_tool_calls": [
                    _mock_tool_call("create_purchase_request_draft", arguments)
                ],
                "mock_stage": stage + 1,
            }

        if intent["material_id"] and intent["create_intent"]:
            return {
                "pending_tool_calls": [
                    _mock_tool_call(
                        "create_purchase_request_draft",
                        {
                            "items": [
                                {
                                    "material_id": intent["material_id"].group(0),
                                    "quantity": intent["quantity"] or 1,
                                }
                            ]
                        },
                    )
                ],
                "mock_stage": stage + 1,
            }

        if intent["stock_intent"] or intent["create_intent"]:
            return {
                "pending_tool_calls": [
                    _mock_tool_call(
                        "get_inventory", {"material_name": intent["material_name"]}
                    )
                ],
                "mock_stage": stage + 1,
            }

        content = (
            "当前未配置 AI_LLM_API_KEY，处于确定性演示模式。"
            "可以问我库存、供应商或申请单状态，例如“抗磨液压油库存还剩多少，"
            "不够的话帮我建一条采购申请”。"
        )
        emit(writer, "token", {"content": content})
        return {"final_text": content, "answer_streamed": True, "mock_stage": stage + 1}

    last_tool = state.get("last_tool") or {}
    name = str(last_tool.get("name") or "")
    data = last_tool.get("data") or {}
    result = {
        "ok": bool(last_tool.get("ok")),
        "data": data,
        "error": last_tool.get("error"),
    }

    if name == "get_inventory":
        if not result["ok"]:
            content = _error_message(result, "查询库存失败。")
            emit(writer, "token", {"content": content})
            return {"final_text": content, "answer_streamed": True, "mock_stage": stage + 1}
        items = data.get("items", [])
        if not intent["create_intent"]:
            summary = _inventory_summary(items)
            if intent["ask_only"] and items and not any(
                item.get("projected_below_safety", item.get("below_safety")) for item in items
            ):
                summary += "\n库存充足，不需要创建采购申请。"
            emit(writer, "token", {"content": summary})
            return {"final_text": summary, "answer_streamed": True, "mock_stage": stage + 1}
        below = [
            item
            for item in items
            if item.get("projected_below_safety", item.get("below_safety"))
        ]
        if not below:
            content = "当前库存充足，不需要创建采购申请。"
            emit(writer, "token", {"content": content})
            return {"final_text": content, "answer_streamed": True, "mock_stage": stage + 1}
        draft_items = [
            {
                "material_id": item["material_id"],
                "quantity": max(
                    1.0,
                    float(
                        item.get("suggested_purchase")
                        if item.get("suggested_purchase") is not None
                        else item.get("shortage") or 0
                    ),
                ),
                "unit_price": 0,
                "remark": "AI 助手按库存与待入库后的缺口生成",
            }
            for item in below[:3]
        ]
        return {
            "pending_tool_calls": [
                _mock_tool_call("create_purchase_request_draft", {"items": draft_items})
            ],
            "mock_stage": stage + 1,
        }

    if name in {"list_suppliers", "get_purchase_request_status"}:
        if not result["ok"]:
            content = _error_message(result, f"{name} 执行失败。")
        else:
            content = _mock_result_text(name, data)
        emit(writer, "token", {"content": content})
        return {"final_text": content, "answer_streamed": True, "mock_stage": stage + 1}

    if name == "create_purchase_request_draft":
        if not result["ok"]:
            content = _error_message(result, "生成采购申请草案失败。")
        else:
            content = "已生成采购申请草案，请核对后确认；确认前不会写入系统。"
        emit(writer, "token", {"content": content})
        return {"final_text": content, "answer_streamed": True, "mock_stage": stage + 1}

    if name == "decide_purchase_request":
        if not result["ok"]:
            content = _error_message(result, "生成审批草案失败。")
        else:
            content = "已生成审批草案，请核对后确认；确认前不会改变申请状态。"
        emit(writer, "token", {"content": content})
        return {"final_text": content, "answer_streamed": True, "mock_stage": stage + 1}

    content = "没有需要继续执行的工具，请补充问题后重试。"
    emit(writer, "token", {"content": content})
    return {"final_text": content, "answer_streamed": True, "mock_stage": stage + 1}


async def prepare(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """把前端历史与知识库片段组装成模型消息，并重置本轮状态。"""
    writer = get_stream_writer()
    node_event(writer, "prepare", "start")
    runtime = _runtime(config)
    input_messages = [
        ChatMessage.model_validate(row) for row in (state.get("input_messages") or [])
    ]
    query = _last_user_query(input_messages)
    memories = runtime.extras.get("memories") or []
    chat_messages = build_messages(
        input_messages,
        state.get("hits") or [],
        tool_enabled=True,
        preferences=runtime.extras.get("preferences") or {},
        history_summary=str(runtime.extras.get("history_summary") or ""),
        memories=memories,
        skill=runtime.skill,
    )
    explicit_handoff = _explicit_handoff_reason(query)
    update: AgentState = {
        "run_id": state.get("run_id") or str(uuid4()),
        "user_id": runtime.tool_context.user_id,
        "query": query,
        "chat_messages": chat_messages,
        "tool_calls_used": 0,
        "step_count": 0,
        "tool_calls_seen": [],
        "model_calls": 0,
        "mock_stage": 0,
        "pending_usage": None,
        "pending_tool_calls": [],
        "pending_confirmation": None,
        "confirmation_decision": None,
        "confirmation_result": None,
        "confirmation_status": None,
        "confirmation_error": None,
        "final_text": "",
        "answer_streamed": False,
        "limit_reached": False,
        "fatal_error": False,
        "last_tool": None,
        "stop_reason": "",
        "memories": memories,
        "memory_used": bool(runtime.extras.get("memory_used")),
        "handoff_requested": bool(explicit_handoff),
        "handoff_reason": explicit_handoff,
        "handoff_summary": query if explicit_handoff else "",
        "handoff_id": "",
        "handoff_status": "",
        "handoff_reply": "",
        "handoff_assigned_name": "",
    }
    node_event(writer, "prepare", "end")
    return update


async def decide(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """根据配置调用真实模型或确定性演示规则，产出工具调用或最终回答。"""
    writer = get_stream_writer()
    node_event(writer, "decide", "start")
    runtime = _runtime(config)
    steps = int(state.get("step_count") or 0)
    if steps >= runtime.settings.agent_max_steps:
        # 到达步数上限直接收尾，避免模型与工具互相来回空转。
        notice = (
            f"本轮处理已达到 {runtime.settings.agent_max_steps} 步上限，"
            "请缩小问题范围后重试。"
        )
        emit(writer, "token", {"content": notice})
        node_event(writer, "decide", "end")
        return {
            "final_text": notice,
            "answer_streamed": True,
            "limit_reached": True,
            "stop_reason": "step_limit",
        }
    if not runtime.settings.llm_configured:
        update = _mock_decide(state, runtime, writer)
    else:
        update = await _model_decide(state, runtime, writer)
    # 每次模型决策计一步，跨检查点累计。
    update["step_count"] = steps + 1
    node_event(writer, "decide", "end")
    return update


async def _model_decide(
    state: AgentState,
    runtime: GraphRuntime,
    writer: Any,
) -> dict[str, Any]:
    """真实模型节点：流式输出 token，并把工具调用留给 tools 节点。"""
    timeout_notice = (
        f"本轮处理已达到 {runtime.settings.agent_timeout_seconds:.0f} 秒上限，"
        "请缩小问题范围后重试。"
    )
    if int(state.get("model_calls") or 0) >= runtime.settings.agent_max_model_calls:
        notice = (
            f"本轮处理已达到 {runtime.settings.agent_max_model_calls} 次模型调用上限，"
            "请缩小问题范围后重试。"
        )
        emit(writer, "token", {"content": notice})
        return {
            "final_text": notice,
            "answer_streamed": True,
            "limit_reached": True,
            "stop_reason": "model_limit",
        }
    if time.monotonic() >= runtime.deadline:
        emit(writer, "token", {"content": timeout_notice})
        return {
            "final_text": timeout_notice,
            "answer_streamed": True,
            "stop_reason": "timeout",
        }
    if runtime.http is None:
        emit(
            writer,
            "error",
            {
                "code": "llm_unavailable",
                "message": "模型客户端未初始化，请稍后重试。",
                "owner": "upstream",
            },
        )
        return {
            "fatal_error": True,
            "answer_streamed": True,
            "stop_reason": "llm_unavailable",
        }

    # 只向模型公开当前角色可用的工具，避免它尝试越权调用后再失败。
    tool_schemas = [
        openai_schema(spec)
        for spec in runtime.tool_runtime.registry.values()
        if spec.enabled
        and spec.allowed(
            runtime.tool_context.permissions,
            authenticated=bool(runtime.tool_context.user_id),
        )
        # 模型只看到技能白名单内的工具，避免它尝试调用范围外能力。
        and (runtime.skill is None or runtime.skill.allows_tool(spec.name))
    ]
    chat_messages = list(state.get("chat_messages") or [])
    collected: dict[str, Any] = {"content": "", "tool_calls": {}, "usage": None}
    started_at = datetime.now(UTC)
    started = time.perf_counter()
    first_token_at: float | None = None
    call_index = int(state.get("model_calls") or 0) + 1
    try:
        remaining = max(runtime.deadline - time.monotonic(), 0.1)
        async with asyncio.timeout(remaining):
            adapter = get_adapter(runtime.settings.llm_provider)
            async for name, payload in adapter.stream_chat(
                runtime.settings,
                runtime.http,
                chat_messages,
                tool_schemas,
                runtime.deadline,
                collected,
            ):
                if name == "token" and first_token_at is None and payload.get("content"):
                    first_token_at = time.perf_counter()
                emit(writer, name, payload)
    except (TimeoutError, httpx.TimeoutException):
        _record_model_span(
            runtime,
            model_name=runtime.settings.llm_model,
            call_index=call_index,
            started_at=started_at,
            started=started,
            first_token_at=first_token_at,
            collected=collected,
            status="timeout",
            error={"code": "timeout", "message": "模型调用超过本轮可用时间"},
        )
        emit(writer, "token", {"content": timeout_notice})
        return {
            "final_text": timeout_notice,
            "answer_streamed": True,
            "stop_reason": "timeout",
        }
    except AgentUpstreamError as error:
        _record_model_span(
            runtime,
            model_name=runtime.settings.llm_model,
            call_index=call_index,
            started_at=started_at,
            started=started,
            first_token_at=first_token_at,
            collected=collected,
            status="error",
            error={"code": error.code, "message": error.message},
        )
        emit(
            writer,
            "error",
            {"code": error.code, "message": error.message, "owner": "upstream"},
        )
        return {
            "fatal_error": True,
            "answer_streamed": True,
            "stop_reason": error.code,
        }

    calls = _collect_tool_calls(collected["tool_calls"])
    content = str(collected["content"])
    usage = (collected["usage"] or {}).get("total_tokens")
    _record_model_span(
        runtime,
        model_name=runtime.settings.llm_model,
        call_index=call_index,
        started_at=started_at,
        started=started,
        first_token_at=first_token_at,
        collected=collected,
        tool_call_count=len(calls),
    )
    if calls:
        chat_messages.append(
            {
                "role": "assistant",
                "content": content or None,
                "tool_calls": calls,
            }
        )
        return {
            "chat_messages": chat_messages,
            "pending_tool_calls": calls,
            "pending_usage": usage,
            "model_calls": int(state.get("model_calls") or 0) + 1,
            "answer_streamed": False,
            "final_text": "",
        }

    if not content.strip():
        content = "模型没有返回内容，请重试或补充问题。"
        emit(writer, "token", {"content": content})
    return {
        "chat_messages": chat_messages,
        "pending_tool_calls": [],
        "model_calls": int(state.get("model_calls") or 0) + 1,
        "final_text": content,
        "answer_streamed": bool(content.strip()),
    }


async def execute_tools(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """执行模型要求的工具；写入工具只生成草案并进入人工确认中断。"""
    writer = get_stream_writer()
    node_event(writer, "tools", "start")
    runtime = _runtime(config)
    calls = state.get("pending_tool_calls") or []
    messages = list(state.get("chat_messages") or [])
    used = int(state.get("tool_calls_used") or 0)
    pending_usage = state.get("pending_usage")
    last_tool: dict[str, Any] | None = state.get("last_tool")
    pending_confirmation: dict[str, Any] | None = None
    limit_reached = False
    stop_reason = str(state.get("stop_reason") or "")
    handoff_requested = False
    handoff_reason = ""
    handoff_summary = ""
    limit_text = ""
    limit_notice = (
        f"已达到本轮工具调用上限（{runtime.settings.agent_max_tool_calls} 次），"
        "请补充信息后重试。"
    )
    duplicate_notice = "检测到重复调用同一工具、同一参数，本轮已停止，请补充新信息后重试。"
    seen = list(state.get("tool_calls_seen") or [])

    if int(state.get("step_count") or 0) >= runtime.settings.agent_max_steps:
        # 工具节点同样检查步数，防止模型连续要求执行工具绕过上限。
        emit(writer, "token", {"content": limit_notice})
        node_event(writer, "tools", "end")
        return {
            "pending_tool_calls": [],
            "limit_reached": True,
            "stop_reason": "step_limit",
            "final_text": limit_notice,
            "answer_streamed": True,
        }

    for index, call in enumerate(calls):
        if used >= runtime.settings.agent_max_tool_calls:
            emit(writer, "token", {"content": limit_notice})
            limit_reached = True
            limit_text = limit_notice
            stop_reason = stop_reason or "tool_limit"
            break
        function = call.get("function") or {}
        name = str(function.get("name") or "")
        arguments = _parse_arguments(function.get("arguments"))
        fingerprint = _tool_fingerprint(name, arguments)
        if fingerprint in seen:
            # 同一工具同一参数只执行一次；重复说明模型在原地打转。
            emit(writer, "token", {"content": duplicate_notice})
            limit_reached = True
            limit_text = duplicate_notice
            stop_reason = "duplicate_tool_call"
            break
        seen.append(fingerprint)
        used += 1
        spec = runtime.tool_runtime.registry.get(name)
        call_id = call.get("id") or f"call_{uuid4().hex[:12]}"
        emit(
            writer,
            "tool_call",
            {
                "id": call_id,
                "name": name,
                "display": spec.display if spec else name,
                "arguments": arguments,
                "read_only": spec.read_only if spec else True,
            },
        )
        execution = await runtime.tool_runtime.execute(
            name,
            arguments,
            runtime.tool_context,
            state.get("run_id") or str(uuid4()),
            token_usage=pending_usage if index == 0 else None,
            deadline=runtime.deadline,
        )
        # 回执编号按本轮工具顺序生成，模型可用 [D1]、[D2] 标注数据出处。
        receipt = {**(execution.receipt or {}), "kind": "business", "index": used}
        # 确认卡片需要提前知道是否建议转人工，避免前端再推导一次业务规则。
        preview = (execution.confirmation or {}).get("draft") or {}
        reasons = handoff_reasons(preview, runtime.settings.handoff_amount_threshold)
        handoff = bool(reasons)
        confirmation_payload = (
            {
                **execution.confirmation,
                "handoff_required": handoff,
                "handoff_reasons": reasons,
            }
            if execution.confirmation
            else None
        )
        emit(
            writer,
            "tool_result",
            {
                "id": call_id,
                "name": name,
                "display": spec.display if spec else name,
                "ok": execution.result.get("ok", False),
                "data": execution.result.get("data"),
                "error": execution.result.get("error"),
                "confirmation": confirmation_payload,
                "status": execution.status,
                "duration_ms": execution.duration_ms,
                # 回执随工具结果一起下发，前端可展开查看来源与观测时间。
                "receipt": receipt,
            },
        )
        # 模型看到的工具结果附带回执，回答中的业务数字可以标注对应回执。
        tool_payload = {
            **execution.result,
            "receipt": receipt,
        }
        messages.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps(tool_payload, ensure_ascii=False),
            }
        )
        last_tool = {
            "name": name,
            "ok": execution.result.get("ok", False),
            "data": execution.result.get("data"),
            "error": execution.result.get("error"),
            "status": execution.status,
        }
        pending_usage = None
        if name == "request_human_handoff" and execution.result.get("ok"):
            data = execution.result.get("data") or {}
            handoff_requested = True
            handoff_reason = str(data.get("reason") or "unresolved")
            handoff_summary = str(data.get("summary") or "").strip()
            emit(
                writer,
                "token",
                {"content": "已记录你的诉求，正在转接人工处理，请稍候。"},
            )
            break
        if execution.confirmation:
            pending_confirmation = {
                "tool_name": name,
                "tool_call_id": call.get("id"),
                "preview": preview,
                "expires_at": execution.confirmation.get("expires_at"),
                "ttl_seconds": execution.confirmation.get("ttl_seconds"),
                "thread_id": runtime.thread_id,
                # 命中任一复核条件时把决定权交回人工，而不是让模型继续推进。
                "handoff_required": handoff,
                "handoff_reasons": reasons,
            }
            if handoff:
                reason_text = "、".join(
                    HANDOFF_REASON_LABELS.get(reason, reason) for reason in reasons
                )
                emit(
                    writer,
                    "warning",
                    {
                        "message": (
                            "本次申请建议由采购员复核后再点确认创建："
                            f"{reason_text}。"
                        )
                    },
                )
            emit(
                writer,
                "token",
                {"content": "已生成采购申请草案，请核对后确认；确认前不会写入系统。"},
            )
            break

    node_event(writer, "tools", "end")
    update: AgentState = {
        "chat_messages": messages,
        "tool_calls_used": used,
        "step_count": int(state.get("step_count") or 0) + 1,
        "tool_calls_seen": seen,
        "pending_tool_calls": [],
        "pending_usage": pending_usage,
        "last_tool": last_tool,
        "pending_confirmation": pending_confirmation,
        "limit_reached": limit_reached,
        "stop_reason": stop_reason or ("tool_limit" if limit_reached else "completed"),
        "handoff_requested": handoff_requested,
        "handoff_reason": handoff_reason,
        "handoff_summary": handoff_summary,
    }
    if limit_reached:
        update["answer_streamed"] = True
        update["final_text"] = limit_text or limit_notice
    return update


async def await_confirmation(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """暂停图执行，等待 /confirm 或 /cancel 恢复。"""
    writer = get_stream_writer()
    node_event(writer, "await_confirmation", "start")
    pending = state.get("pending_confirmation") or {}
    decision = interrupt({"confirmation": pending})
    if not isinstance(decision, dict):
        decision = {"decision": "cancelled"}
    node_event(writer, "await_confirmation", "end")
    return {"confirmation_decision": str(decision.get("decision") or "cancelled")}


async def create_handoff(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """创建转人工记录并发出明确事件；后续节点负责 interrupt 挂起。"""
    writer = get_stream_writer()
    node_event(writer, "create_handoff", "start")
    runtime = _runtime(config)
    store = runtime.handoffs
    if store is None:
        content = "转人工服务暂时不可用，请稍后再试。"
        emit(writer, "warning", {"message": content})
        node_event(writer, "create_handoff", "end")
        return {
            "handoff_requested": False,
            "final_text": content,
            "answer_streamed": True,
            "stop_reason": "handoff_failed",
        }
    query = str(state.get("query") or "").strip()
    summary = str(state.get("handoff_summary") or query).strip()
    if not summary:
        summary = "用户请求人工处理当前会话。"
    summary = summary[: runtime.settings.handoff_summary_max_chars]
    last_tool = state.get("last_tool") or {}
    context = {
        "query": query[:500],
        "hits": len(state.get("hits") or []),
        "tool_calls_used": int(state.get("tool_calls_used") or 0),
        "last_tool": {
            "name": str(last_tool.get("name") or ""),
            "status": str(last_tool.get("status") or ""),
            "ok": bool(last_tool.get("ok")),
        },
    }
    try:
        item = await store.create(
            handoff_id=state.get("handoff_id") or str(uuid4()),
            thread_id=runtime.thread_id,
            run_id=str(state.get("run_id") or ""),
            conversation_id=str(runtime.extras.get("conversation_id") or ""),
            user_id=runtime.tool_context.user_id,
            user_name=runtime.tool_context.user_name,
            user_role=runtime.tool_context.role,
            department=runtime.tool_context.department or "未分配部门",
            reason=str(state.get("handoff_reason") or "unresolved"),
            summary=summary,
            context=context,
        )
    except Exception:
        logger.exception("创建转人工记录失败：thread_id=%s", runtime.thread_id)
        content = "转人工记录创建失败，请稍后重试或联系管理员。"
        emit(writer, "warning", {"message": content})
        node_event(writer, "create_handoff", "end")
        return {
            "handoff_requested": False,
            "final_text": content,
            "answer_streamed": True,
            "stop_reason": "handoff_failed",
        }
    emit(
        writer,
        "handoff",
        {
            "id": item["id"],
            "status": item["status"],
            "status_label": item["status_label"],
            "reason": item["reason"],
            "reason_label": item["reason_label"],
            "summary": item["summary"],
            "department": item["department"],
            "created_at": item["created_at"].isoformat()
            if isinstance(item["created_at"], datetime)
            else str(item["created_at"]),
        },
    )
    content = "已转人工处理，当前会话会保留上下文；人工回复后可在转人工记录中查看。"
    emit(writer, "token", {"content": content})
    node_event(writer, "create_handoff", "end")
    return {
        "handoff_id": item["id"],
        "handoff_status": item["status"],
        "final_text": content,
        "answer_streamed": True,
        "stop_reason": "handoff_pending",
    }


async def await_handoff(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """用 LangGraph interrupt 挂起当前运行，保留检查点等待人工回复。"""
    writer = get_stream_writer()
    node_event(writer, "await_handoff", "start")
    decision = interrupt(
        {
            "handoff": {
                "id": state.get("handoff_id") or "",
                "status": "waiting_human",
                "summary": state.get("handoff_summary") or "",
            }
        }
    )
    if not isinstance(decision, dict):
        decision = {}
    reply = str(decision.get("reply") or "").strip()
    assigned_name = str(decision.get("assigned_name") or "人工客服").strip()
    node_event(writer, "await_handoff", "end")
    return {
        "handoff_reply": reply,
        "handoff_assigned_name": assigned_name,
        "handoff_status": "resumed",
    }


async def apply_handoff(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """恢复后把人工回复写入记录，并直接作为本轮最终回答。"""
    writer = get_stream_writer()
    node_event(writer, "apply_handoff", "start")
    runtime = _runtime(config)
    reply = str(state.get("handoff_reply") or "").strip()
    assigned_name = str(state.get("handoff_assigned_name") or "人工客服").strip()
    handoff_id = str(state.get("handoff_id") or "")
    if handoff_id and runtime.handoffs is not None:
        try:
            await runtime.handoffs.close(handoff_id, reply=reply)
        except Exception:
            logger.warning("关闭转人工记录失败：id=%s", handoff_id, exc_info=True)
    content = f"{assigned_name}回复：{reply}" if reply else "人工客服已处理本次会话。"
    node_event(writer, "apply_handoff", "end")
    return {
        "handoff_status": "closed",
        "final_text": content,
        "answer_streamed": False,
        "stop_reason": "handoff_resumed",
    }


async def _execute_pending_write(runtime: GraphRuntime, pending: PendingWrite) -> dict[str, Any]:
    """按确认凭证类型调用对应业务接口，屏蔽下划线前缀的内部回执字段。"""
    payload = {
        key: value
        for key, value in pending.payload.items()
        if not key.startswith("_")
    }
    if pending.tool_name == "decide_purchase_request":
        request_id = str(payload.pop("requestId", "") or "")
        action = str(payload.pop("action", "approve") or "approve")
        if not request_id:
            raise ValueError("审批确认缺少采购申请 ID")
        suffix = "approve" if action == "approve" else "reject"
        return await runtime.business.post(
            f"/purchase-requests/{request_id}/{suffix}",
            runtime.tool_context.authorization,
            {"comment": payload.get("comment") or ""},
        )
    # 采购申请创建继续沿用既有幂等键，业务服务据此返回原单据。
    if pending.idempotency_key:
        payload["idempotencyKey"] = pending.idempotency_key
    return await runtime.business.post(
        "/purchase-requests",
        runtime.tool_context.authorization,
        payload,
    )


def _write_action_label(pending: PendingWrite) -> str:
    """从待确认载荷读取面向用户的动作名称，缺失时回退为工具名。"""
    return str(pending.payload.get("_receipt_label") or pending.tool_name)


async def _mark_receipt(
    runtime: GraphRuntime,
    pending: PendingWrite,
    status: str,
    *,
    result: Any = None,
    error: Any = None,
) -> dict[str, Any] | None:
    """确认回执落库失败只记日志，不能把已完成的业务写入误报成失败。"""
    try:
        return await runtime.receipts.mark_decision(
            idempotency_key=pending.idempotency_key,
            status=status,
            confirmed_by=runtime.tool_context.user_id,
            confirmed_by_name=runtime.tool_context.user_name,
            confirmed_role=runtime.tool_context.role,
            result=result,
            error=error,
            result_ref=str((result or {}).get("requestNo") or "")
            if isinstance(result, dict)
            else "",
        )
    except Exception:
        logger.warning("确认回执更新失败：trace_id=%s", pending.trace_id, exc_info=True)
        return None


async def _audit_confirmation(
    runtime: GraphRuntime,
    pending: PendingWrite,
    *,
    action: str,
    allowed: bool,
    result_status: str,
    confirmation_status: str,
    deny_reason: str = "",
    result: Any = None,
    error: Any = None,
    receipt: dict[str, Any] | None = None,
) -> None:
    """记录确认、取消或失效动作；与工具调用分开留痕，失败不影响图恢复。"""
    context = runtime.tool_context
    spec = runtime.tool_runtime.registry.get(pending.tool_name)
    error_payload = error if isinstance(error, dict) else {}
    # 只有实际通过的确认才记确认人与时间，取消/拒绝/过期仅保留操作账号。
    confirmed = confirmation_status == "confirmed"
    await safe_record_audit(
        runtime.audits or ToolAuditStore(),
        user_id=context.user_id,
        user_name=context.user_name,
        role=context.role,
        department=context.department,
        tool_name=pending.tool_name,
        display=spec.display if spec else pending.tool_name,
        read_write="write",
        action=action,
        arguments=pending.preview,
        result_status=result_status,
        result=result if result is not None else {"ok": False, "error": error_payload},
        error_message=str(error_payload.get("message") or ""),
        confirmation_required=True,
        confirmation_status=confirmation_status,
        confirmed_by=context.user_id if confirmed else "",
        confirmed_by_name=context.user_name if confirmed else "",
        confirmed_role=context.role if confirmed else "",
        confirmed_department=context.department if confirmed else "",
        confirmed_at=datetime.now(UTC) if confirmed else None,
        run_id=pending.trace_id,
        trace_id=pending.trace_id,
        thread_id=pending.thread_id,
        receipt_id=str((receipt or {}).get("id") or ""),
        source_scope=str(
            (receipt or {}).get("source_scope") or (spec.source_scope if spec else "")
        ),
        allowed=allowed,
        deny_reason=deny_reason,
    )


async def apply_confirmation(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """恢复执行后处理人工决定；批准时才真正调用 NestJS 业务接口。"""
    writer = get_stream_writer()
    node_event(writer, "apply_confirmation", "start")
    runtime = _runtime(config)
    decision = state.get("confirmation_decision")
    pending: PendingWrite | None = runtime.pending_write
    if decision == "cancelled":
        receipt = None
        if pending is not None:
            receipt = await _mark_receipt(runtime, pending, "cancelled")
            await _audit_confirmation(
                runtime,
                pending,
                action="cancel_write",
                allowed=False,
                result_status="cancelled",
                confirmation_status="cancelled",
                deny_reason="cancelled_by_user",
                error={"code": "cancelled_by_user", "message": "用户取消写入，未执行"},
                receipt=receipt,
            )
        content = "已取消本次操作，草案不会写入系统。"
        node_event(writer, "apply_confirmation", "end")
        return {
            "pending_confirmation": None,
            "confirmation_status": "cancelled",
            "confirmation_result": None,
            "final_text": content,
            "answer_streamed": False,
        }
    if decision != "approved":
        receipt = None
        if pending is not None:
            receipt = await _mark_receipt(
                runtime,
                pending,
                "expired",
                error={"code": "confirmation_expired", "message": "确认凭证已失效"},
            )
            await _audit_confirmation(
                runtime,
                pending,
                action="confirm_write",
                allowed=False,
                result_status="denied",
                confirmation_status="declined",
                deny_reason="confirmation_declined",
                error={"code": "confirmation_declined", "message": "未获得显式确认，未执行写入"},
                receipt=receipt,
            )
        content = "确认凭证不存在、已使用或已过期，请重新生成草案。"
        node_event(writer, "apply_confirmation", "end")
        return {
            "pending_confirmation": None,
            "confirmation_status": "expired",
            "confirmation_error": {"code": "confirmation_expired", "message": content},
            "final_text": content,
            "answer_streamed": False,
        }

    if pending is None:
        content = "确认凭证不存在、已使用或已过期，请重新生成草案。"
        node_event(writer, "apply_confirmation", "end")
        return {
            "pending_confirmation": None,
            "confirmation_status": "expired",
            "confirmation_error": {"code": "confirmation_expired", "message": content},
            "final_text": content,
            "answer_streamed": False,
        }

    started = time.perf_counter()
    # 同一幂等键已有成功回执时直接返回原结果，避免网络重试造成重复审批或建单。
    try:
        existing = await runtime.receipts.find_by_idempotency_key(pending.idempotency_key)
    except Exception:
        existing = None
        logger.warning("读取确认回执失败：trace_id=%s", pending.trace_id, exc_info=True)
    if (
        existing
        and existing.get("status") == "succeeded"
        and isinstance(existing.get("result"), dict)
    ):
        created = existing["result"]
        await _audit_confirmation(
            runtime,
            pending,
            action="confirm_write",
            allowed=True,
            result_status="succeeded",
            confirmation_status="confirmed",
            result=created,
            receipt=existing,
        )
        status = str(created.get("status") or "draft")
        label = REQUEST_STATUS_LABELS.get(status, status)
        content = (
            f"已完成{_write_action_label(pending)}"
            f"（{created.get('requestNo') or pending.trace_id}，{label}）。"
        )
        node_event(writer, "apply_confirmation", "end")
        return {
            "pending_confirmation": None,
            "confirmation_status": "confirmed",
            "confirmation_result": created,
            "final_text": content,
            "answer_streamed": False,
            "stop_reason": "completed",
        }

    try:
        created = await _execute_pending_write(runtime, pending)
        if not isinstance(created, dict):
            raise ValueError("业务接口返回结构不符合约定")
    except BusinessError as error:
        # 超时或上游 5xx 时写入可能已经成功，只能标记未知并让用户去列表核对。
        unknown = error.code in {"timeout", "business_unavailable"} or (
            error.status_code or 0
        ) >= 500
        status = "unknown" if unknown else "failed"
        content = (
            f"已提交{_write_action_label(pending)}请求，但业务服务响应超时，结果未知。"
            "请稍后到采购申请列表核对，不要重复提交。"
            if unknown
            else error.message
        )
        receipt = await _mark_receipt(
            runtime,
            pending,
            status,
            error={"code": error.code, "message": error.message},
        )
        forbidden = error.code in {"forbidden", "unauthorized"} or error.status_code == 403
        await _audit_confirmation(
            runtime,
            pending,
            action="confirm_write",
            allowed=not forbidden,
            result_status="forbidden" if forbidden else status,
            confirmation_status="confirmed",
            deny_reason="forbidden" if forbidden else "",
            error={"code": error.code, "message": error.message},
            receipt=receipt,
        )
        await record_trace(
            runtime.pool,  # type: ignore[arg-type]
            trace_id=pending.trace_id,
            tool_name=pending.tool_name,
            arguments=pending.preview,
            status="confirm_unknown" if unknown else "confirm_failed",
            duration_ms=int((time.perf_counter() - started) * 1000),
            error={"code": error.code, "message": error.message},
        )
        node_event(writer, "apply_confirmation", "end")
        return {
            "pending_confirmation": None,
            "confirmation_status": status,
            "confirmation_error": {"code": error.code, "message": error.message},
            "final_text": content,
            "answer_streamed": False,
            "stop_reason": "write_unknown" if unknown else "write_failed",
        }
    except Exception:
        # 网络中断同样无法判断业务侧是否已提交，按未知处理而不是失败。
        logger.exception("确认写入失败：trace_id=%s", pending.trace_id)
        receipt = await _mark_receipt(
            runtime,
            pending,
            "unknown",
            error={"code": "write_unknown", "message": "确认写入结果未知"},
        )
        await _audit_confirmation(
            runtime,
            pending,
            action="confirm_write",
            allowed=True,
            result_status="unknown",
            confirmation_status="confirmed",
            error={"code": "write_unknown", "message": "确认创建结果未知"},
            receipt=receipt,
        )
        await record_trace(
            runtime.pool,  # type: ignore[arg-type]
            trace_id=pending.trace_id,
            tool_name=pending.tool_name,
            arguments=pending.preview,
            status="confirm_unknown",
            duration_ms=int((time.perf_counter() - started) * 1000),
            error={"code": "write_unknown", "message": "确认创建结果未知"},
        )
        node_event(writer, "apply_confirmation", "end")
        return {
            "pending_confirmation": None,
            "confirmation_status": "unknown",
            "confirmation_error": {
                "code": "write_unknown",
                "message": "确认写入结果未知，请到业务列表核对。",
            },
            "final_text": (
                "已提交业务请求，但连接中断，结果未知。"
                "请稍后到采购申请列表核对，不要重复提交。"
            ),
            "answer_streamed": False,
            "stop_reason": "write_unknown",
        }

    receipt = await _mark_receipt(runtime, pending, "succeeded", result=created)
    await _audit_confirmation(
        runtime,
        pending,
        action="confirm_write",
        allowed=True,
        result_status="succeeded",
        confirmation_status="confirmed",
        result=created,
        receipt=receipt,
    )
    await record_trace(
        runtime.pool,  # type: ignore[arg-type]
        trace_id=pending.trace_id,
        tool_name=pending.tool_name,
        arguments=pending.preview,
        status="confirmed",
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    status = str(created.get("status") or "draft")
    label = REQUEST_STATUS_LABELS.get(status, status)
    content = (
        f"已完成{_write_action_label(pending)}"
        f" {created.get('requestNo') or pending.trace_id}（{label}）。"
    )
    node_event(writer, "apply_confirmation", "end")
    return {
        "pending_confirmation": None,
        "confirmation_status": "confirmed",
        "confirmation_result": created,
        "final_text": content,
        "answer_streamed": False,
        "stop_reason": "completed",
    }


async def finalize(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """补齐最终文本或结束标记，保证没有工具调用时也有可读输出。"""
    writer = get_stream_writer()
    node_event(writer, "finalize", "start")
    if not state.get("answer_streamed") and not state.get("fatal_error"):
        content = state.get("final_text") or "本轮处理已结束，请补充问题后重试。"
        emit(writer, "token", {"content": content})
    # 停止原因与预算用量随 done 事件回传，前端无需依赖服务端日志也能解释结果。
    emit(
        writer,
        "done",
        {
            "stop_reason": str(state.get("stop_reason") or "completed"),
            "tool_calls_used": int(state.get("tool_calls_used") or 0),
            "model_calls": int(state.get("model_calls") or 0),
            "step_count": int(state.get("step_count") or 0),
        },
    )
    node_event(writer, "finalize", "end")
    return {"finished": True}
