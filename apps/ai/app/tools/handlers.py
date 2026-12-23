"""采购业务工具的实现；所有数据访问都经 BusinessAPI 调用 NestJS。"""

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from app.services.business_api import BusinessAPI, BusinessError
from app.tools.models import (
    DecideRequest,
    DraftRequest,
    HumanHandoffRequest,
    InventoryMovementQuery,
    InventoryQuery,
    InvoiceQuery,
    MemoryRememberRequest,
    OrderStatusQuery,
    PaymentQuery,
    PendingApprovalQuery,
    QuotationQuery,
    RequestStatusQuery,
    SupplierQuery,
)
from app.tools.permissions import APPROVAL_APPROVE, APPROVAL_REJECT

# 前端与模型共用的状态中文名，避免各处重复维护。
REQUEST_STATUS_LABELS = {
    "draft": "草稿",
    "submitted": "待审批",
    "approved": "已通过",
    "rejected": "已驳回",
    "ordered": "已下单",
    "received": "已入库",
}

# 采购订单状态中文名，覆盖下单、确认、入库与取消。
ORDER_STATUS_LABELS = {
    "draft": "草稿",
    "ordered": "已下单",
    "confirmed": "已确认",
    "received": "已入库",
    "cancelled": "已取消",
}

# 报价状态中文名，区分待处理、中选与淘汰，避免前端各自翻译。
QUOTATION_STATUS_LABELS = {
    "submitted": "待比价",
    "selected": "已选中",
    "rejected": "已淘汰",
}

# 发票状态中文名，与付款重算结果保持一致。
INVOICE_STATUS_LABELS = {
    "issued": "已开票",
    "partially_paid": "部分付款",
    "paid": "已付款",
}

# 库存流水类型中文名，调整流水允许正负增量。
MOVEMENT_TYPE_LABELS = {
    "IN": "入库",
    "OUT": "出库",
    "ADJUST": "盘点调整",
}

# 付款方式中文名，未知值直接回显，便于排查历史数据。
PAYMENT_METHOD_LABELS = {
    "bank": "银行转账",
    "cash": "现金",
    "other": "其他",
}


@dataclass
class ToolContext:
    """一次工具调用所需的业务客户端与当前用户凭据。"""

    business: BusinessAPI
    authorization: str
    # 服务端已校验的用户标识与角色，仅用于审计和权限判断。
    user_id: str = ""
    role: str = ""
    # 登录会话中的显示名，用于确认回执记录确认人。
    user_name: str = ""
    # 登录会话中的所属部门，用于审计与数据范围展示。
    department: str = ""
    # 权限集合在执行层再次校验，防止模型虚构未公开的工具名。
    permissions: frozenset[str] = frozenset()
    # 当前 LangGraph 会话线程，确认凭证用它恢复暂停的图。
    thread_id: str = ""
    # 本轮运行标识，长期记忆与转人工记录据此溯源。
    run_id: str = ""
    # 工具调用来源：chat 表示网页助手，mcp 表示 MCP 客户端；审计据此区分入口。
    source: str = "chat"
    # MCP 客户端名称与版本摘要，仅用于审计展示，不参与权限判断。
    client: str = ""
    # 用户长期记忆仓储；工具写入时仍按当前 user_id 强隔离。
    memories: Any = None
    # 与知识库共用的向量提供方，保证记忆向量空间和维度一致。
    memory_provider: Any = None
    # 用户是否开启长期记忆；关闭后工具拒绝自动写入。
    memory_enabled: bool = True
    # 当前技能允许调用的工具白名单；None 表示未选择技能，沿用全量权限集合。
    allowed_tools: frozenset[str] | None = None
    # 当前技能标识与版本，用于越权审计、模型 span 与问题回放。
    skill_id: str = ""
    skill_version: str = ""
    # 当前技能展示名，用于拦截提示里给出可读技能名称。
    skill_name: str = ""


def success(data: Any) -> dict[str, Any]:
    """统一的成功返回结构，模型和前端无需区分工具。"""
    return {"ok": True, "data": data, "error": None}


# 错误责任方决定前端给什么按钮：用户补信息、系统重试、换账号或上游恢复。
ERROR_OWNERS: dict[str, str] = {
    "invalid_arguments": "user",
    "not_found": "user",
    "business_rejected": "user",
    "forbidden": "permission",
    "forbidden_tool": "permission",
    # 技能白名单拒绝同样归因于权限，而不是让用户重试。
    "skill_tool_not_allowed": "permission",
    "unauthorized": "permission",
    "unknown_tool": "agent",
    "timeout": "system",
    "internal_error": "system",
    "business_unavailable": "upstream",
    # 写入结果未知时需要用户去业务列表核对，因此把动作归给用户。
    "write_unknown": "user",
}


def failure(
    code: str, message: str, data: Any = None, owner: str | None = None
) -> dict[str, Any]:
    """统一的失败返回结构，message 必须是可读中文，并标明责任方。"""
    return {
        "ok": False,
        "data": data,
        "error": {
            "code": code,
            "message": message,
            "owner": owner or ERROR_OWNERS.get(code, "system"),
        },
    }


def _to_float(value: Any) -> float | None:
    """Prisma Decimal 经 JSON 序列化后是字符串，统一转成数字。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    """把业务字段规范成可搜索文本，None 与嵌套对象不会触发字符串异常。"""
    return str(value) if value is not None else ""


def _matches_keyword(values: list[Any], keyword: str) -> bool:
    """任一字段包含关键字即命中；空关键字不做过滤。"""
    normalized = keyword.strip().casefold()
    if not normalized:
        return True
    return any(normalized in _text(value).casefold() for value in values)


async def get_inventory(args: InventoryQuery, context: ToolContext) -> dict[str, Any]:
    """查询库存结存；物料不存在时返回可选物料，帮助模型纠正参数。"""
    keyword = (args.material_name or "").strip()
    result = await context.business.get(
        "/inventory/summary",
        context.authorization,
        params={"keyword": keyword} if keyword else None,
    )
    items = result.get("items", []) if isinstance(result, dict) else []

    if keyword and not items:
        # 关键字无命中时再取全量名称，错误信息才能给出可操作的候选。
        all_items = await context.business.get("/inventory/summary", context.authorization)
        available = [item["name"] for item in all_items.get("items", [])[:10]]
        options = "、".join(available) if available else "暂无物料"
        return failure(
            "material_not_found",
            f"物料『{keyword}』不存在，可选：{options}",
            {"available_materials": available},
        )

    if keyword:
        # 名称或编码完全匹配时收敛为单条，避免相近物料干扰模型判断。
        exact = [
            item for item in items if item.get("name") == keyword or item.get("code") == keyword
        ]
        if exact:
            items = exact

    normalized = [
        {
            "material_id": item["materialId"],
            "code": item.get("code"),
            "name": item.get("name"),
            "spec": item.get("spec"),
            "unit": item.get("unit"),
            "status": item.get("status"),
            "balance": _to_float(item.get("balance")),
            "pending_inbound": _to_float(item.get("pendingInbound")) or 0.0,
            "projected_balance": _to_float(item.get("projectedBalance")),
            "safety_stock": _to_float(item.get("safetyStock")),
            "below_safety": bool(item.get("belowSafety")),
            "shortage": _to_float(item.get("shortage")),
            "projected_below_safety": bool(
                item.get("projectedBelowSafety", item.get("belowSafety"))
            ),
            "suggested_purchase": _to_float(item.get("suggestedPurchase")),
        }
        for item in items
    ]
    # 优先展示计入待入库后仍有缺口的物料，避免被在途数量覆盖的条目挤占前列。
    normalized.sort(
        key=lambda item: (not item["projected_below_safety"], item["code"] or "")
    )
    return success(
        {
            "items": normalized[:20],
            "count": len(normalized),
            "below_safety_count": sum(1 for item in normalized if item["below_safety"]),
            "projected_below_safety_count": sum(
                1 for item in normalized if item["projected_below_safety"]
            ),
        }
    )


async def list_suppliers(args: SupplierQuery, context: ToolContext) -> dict[str, Any]:
    """列出供应商及状态，供建单时选择有效 supplier_id。"""
    keyword = (args.keyword or "").strip()
    result = await context.business.get(
        "/suppliers",
        context.authorization,
        params={"keyword": keyword} if keyword else None,
    )
    items = [
        {
            "supplier_id": item.get("id"),
            "code": item.get("code"),
            "name": item.get("name"),
            "contact_name": item.get("contactName"),
            "contact_phone": item.get("contactPhone"),
            "email": item.get("email"),
            "status": item.get("status"),
            "status_label": "启用" if item.get("status") == "enabled" else "停用",
        }
        for item in result.get("items", [])[:50]
    ]
    return success({"items": items, "count": len(items)})


async def get_purchase_request_status(
    args: RequestStatusQuery, context: ToolContext
) -> dict[str, Any]:
    """按单号返回申请阶段、明细与审批记录。"""
    request_no = args.request_no.strip()
    try:
        request = await context.business.get(
            f"/purchase-requests/by-no/{quote(request_no, safe='')}",
            context.authorization,
        )
    except BusinessError as error:
        if error.code == "not_found":
            return failure(
                "request_not_found",
                f"未找到采购申请『{request_no}』。请确认单号，且当前账号只能查询本人或有审批权限的申请。",
            )
        raise

    status = request.get("status")
    approvals = [
        {
            "action": record.get("action"),
            "action_label": "通过" if record.get("action") == "approve" else "驳回",
            "comment": record.get("comment"),
            "approver": (record.get("approver") or {}).get("displayName"),
            "created_at": record.get("createdAt"),
        }
        for record in request.get("approvals", [])
    ]
    items = [
        {
            "material_name": (item.get("material") or {}).get("name"),
            "material_code": (item.get("material") or {}).get("code"),
            "unit": (item.get("material") or {}).get("unit"),
            "quantity": _to_float(item.get("quantity")),
            "unit_price": _to_float(item.get("unitPrice")),
            "amount": _to_float(item.get("amount")),
        }
        for item in request.get("items", [])
    ]
    return success(
        {
            "request_no": request.get("requestNo"),
            "title": request.get("title"),
            "status": status,
            "status_label": REQUEST_STATUS_LABELS.get(status, status),
            "total_amount": _to_float(request.get("totalAmount")),
            "applicant": (request.get("applicant") or {}).get("displayName"),
            "created_at": request.get("createdAt"),
            "submitted_at": request.get("submittedAt"),
            "items": items,
            "approvals": approvals,
        }
    )


async def get_purchase_order_status(
    args: OrderStatusQuery, context: ToolContext
) -> dict[str, Any]:
    """查询采购订单进度；只返回当前账号可见的订单，并裁剪成紧凑结构。"""
    params: dict[str, Any] = {}
    keyword = (args.keyword or "").strip()
    status = (args.status or "").strip()
    if keyword:
        params["keyword"] = keyword
    if status:
        params["status"] = status
    result = await context.business.get(
        "/orders", context.authorization, params=params or None
    )
    items = result.get("items", []) if isinstance(result, dict) else []
    orders = [
        {
            "order_no": item.get("orderNo"),
            "status": item.get("status"),
            "status_label": ORDER_STATUS_LABELS.get(
                str(item.get("status")), str(item.get("status"))
            ),
            "supplier": (item.get("supplier") or {}).get("name"),
            "total_amount": _to_float(item.get("totalAmount")),
            "expected_date": item.get("expectedDate"),
            "created_at": item.get("createdAt"),
        }
        for item in items[: args.limit]
    ]
    return success(
        {
            "count": len(orders),
            "total": int(result.get("total") or len(orders)),
            "items": orders,
        }
    )


async def get_quotation_comparison(
    args: QuotationQuery, context: ToolContext
) -> dict[str, Any]:
    """查询报价并按金额比较；只保留回答比价问题所需字段。"""
    result = await context.business.get("/quotations", context.authorization)
    items = result.get("items", []) if isinstance(result, dict) else []
    keyword = (args.keyword or "").strip()
    status_filter = (args.status or "").strip()
    filtered = [
        item
        for item in items
        if (not status_filter or item.get("status") == status_filter)
        and _matches_keyword(
            [
                item.get("quotationNo"),
                (item.get("rfq") or {}).get("rfqNo"),
                (item.get("supplier") or {}).get("name"),
                (item.get("supplier") or {}).get("code"),
                (item.get("purchaseOrder") or {}).get("orderNo"),
            ],
            keyword,
        )
    ]
    quotes = [
        {
            "quotation_no": item.get("quotationNo"),
            "rfq_no": (item.get("rfq") or {}).get("rfqNo"),
            "rfq_title": (item.get("rfq") or {}).get("title"),
            "supplier": (item.get("supplier") or {}).get("name"),
            "supplier_code": (item.get("supplier") or {}).get("code"),
            "total_amount": _to_float(item.get("totalAmount")),
            "status": item.get("status"),
            "status_label": QUOTATION_STATUS_LABELS.get(
                str(item.get("status")), str(item.get("status"))
            ),
            "valid_until": item.get("validUntil"),
            "order_no": (item.get("purchaseOrder") or {}).get("orderNo"),
            "created_at": item.get("createdAt"),
        }
        for item in filtered[: args.limit]
    ]
    # 最低价只从仍在比价中的报价计算，已选中或淘汰的报价不再参与推荐。
    active = [
        quote
        for quote in quotes
        if quote["status"] == "submitted" and quote["total_amount"] is not None
    ]
    lowest = min(active, key=lambda quote: quote["total_amount"]) if active else None
    return success(
        {
            "count": len(quotes),
            "total": len(filtered),
            "items": quotes,
            "lowest": (
                {
                    "quotation_no": lowest.get("quotation_no"),
                    "supplier": lowest.get("supplier"),
                    "total_amount": lowest.get("total_amount"),
                }
                if lowest
                else None
            ),
        }
    )


async def get_invoice_status(args: InvoiceQuery, context: ToolContext) -> dict[str, Any]:
    """查询发票与未付余额，关键字同时覆盖发票号、订单号和供应商。"""
    result = await context.business.get("/invoices", context.authorization)
    items = result.get("items", []) if isinstance(result, dict) else []
    keyword = (args.keyword or "").strip()
    status_filter = (args.status or "").strip()
    filtered = [
        item
        for item in items
        if (not status_filter or item.get("status") == status_filter)
        and _matches_keyword(
            [
                item.get("invoiceNo"),
                (item.get("order") or {}).get("orderNo"),
                ((item.get("order") or {}).get("supplier") or {}).get("name"),
            ],
            keyword,
        )
    ]
    invoices = [
        {
            "invoice_no": item.get("invoiceNo"),
            "order_no": (item.get("order") or {}).get("orderNo"),
            "supplier": ((item.get("order") or {}).get("supplier") or {}).get("name"),
            "amount": _to_float(item.get("amount")),
            "tax_amount": _to_float(item.get("taxAmount")),
            "remaining_amount": _to_float(item.get("remainingAmount")),
            "status": item.get("status"),
            "status_label": INVOICE_STATUS_LABELS.get(
                str(item.get("status")), str(item.get("status"))
            ),
            "issued_at": item.get("issuedAt"),
            "created_at": item.get("createdAt"),
        }
        for item in filtered[: args.limit]
    ]
    return success(
        {
            "count": len(invoices),
            "total": len(filtered),
            "items": invoices,
        }
    )


async def get_payment_status(args: PaymentQuery, context: ToolContext) -> dict[str, Any]:
    """查询付款记录；按发票未付余额回答时要同时核对发票工具结果。"""
    result = await context.business.get("/payments", context.authorization)
    items = result.get("items", []) if isinstance(result, dict) else []
    keyword = (args.keyword or "").strip()
    method_filter = (args.method or "").strip()
    filtered = [
        item
        for item in items
        if (not method_filter or item.get("method") == method_filter)
        and _matches_keyword(
            [
                item.get("paymentNo"),
                (item.get("invoice") or {}).get("invoiceNo"),
                ((item.get("invoice") or {}).get("order") or {}).get("orderNo"),
                (
                    ((item.get("invoice") or {}).get("order") or {}).get("supplier") or {}
                ).get("name"),
            ],
            keyword,
        )
    ]
    payments = [
        {
            "payment_no": item.get("paymentNo"),
            "invoice_no": (item.get("invoice") or {}).get("invoiceNo"),
            "order_no": ((item.get("invoice") or {}).get("order") or {}).get("orderNo"),
            "supplier": (
                ((item.get("invoice") or {}).get("order") or {}).get("supplier") or {}
            ).get("name"),
            "amount": _to_float(item.get("amount")),
            "method": item.get("method"),
            "method_label": PAYMENT_METHOD_LABELS.get(
                str(item.get("method")), str(item.get("method"))
            ),
            "status": item.get("status"),
            "paid_at": item.get("paidAt"),
            "created_at": item.get("createdAt"),
        }
        for item in filtered[: args.limit]
    ]
    return success(
        {
            "count": len(payments),
            "total": len(filtered),
            "items": payments,
        }
    )


async def get_inventory_movements(
    args: InventoryMovementQuery, context: ToolContext
) -> dict[str, Any]:
    """查询库存流水；物料、单号与备注都参与关键字匹配。"""
    result = await context.business.get("/inventory/movements", context.authorization)
    items = result.get("items", []) if isinstance(result, dict) else []
    keyword = (args.material_name or "").strip()
    type_filter = (args.type or "").strip()
    filtered = [
        item
        for item in items
        if (not type_filter or item.get("type") == type_filter)
        and _matches_keyword(
            [
                (item.get("material") or {}).get("name"),
                (item.get("material") or {}).get("code"),
                item.get("referenceNo"),
                item.get("remark"),
            ],
            keyword,
        )
    ]
    movements = [
        {
            "movement_id": item.get("id"),
            "material_name": (item.get("material") or {}).get("name"),
            "material_code": (item.get("material") or {}).get("code"),
            "unit": (item.get("material") or {}).get("unit"),
            "type": item.get("type"),
            "type_label": MOVEMENT_TYPE_LABELS.get(
                str(item.get("type")), str(item.get("type"))
            ),
            "quantity": _to_float(item.get("quantity")),
            "reference_no": item.get("referenceNo"),
            "remark": item.get("remark"),
            "created_at": item.get("createdAt"),
        }
        for item in filtered[: args.limit]
    ]
    return success(
        {
            "count": len(movements),
            "total": len(filtered),
            "items": movements,
        }
    )


async def list_pending_approvals(
    args: PendingApprovalQuery, context: ToolContext
) -> dict[str, Any]:
    """查询当前审批人的待办申请；业务接口会再次校验审批角色。"""
    result = await context.business.get("/approvals/pending", context.authorization)
    items = result.get("items", []) if isinstance(result, dict) else []
    normalized = [
        {
            "request_no": item.get("requestNo"),
            "title": item.get("title"),
            "applicant": (item.get("applicant") or {}).get("displayName"),
            "total_amount": _to_float(item.get("totalAmount")),
            "item_count": len(item.get("items") or []),
            "submitted_at": item.get("submittedAt"),
        }
        for item in items[: args.limit]
    ]
    return success({"items": normalized, "count": len(normalized), "total": result.get("total", 0)})


async def create_purchase_request_draft(args: DraftRequest, context: ToolContext) -> dict[str, Any]:
    """校验物料与供应商并生成预览；真正写入留到用户确认之后。"""
    preview_items = []
    payload_items = []
    total_amount = 0.0

    for item in args.items:
        try:
            material = await context.business.get(
                f"/materials/{quote(item.material_id, safe='')}", context.authorization
            )
        except BusinessError as error:
            if error.code == "not_found":
                return failure(
                    "material_not_found",
                    f"物料 ID『{item.material_id}』不存在，请先调用 get_inventory 获取有效物料。",
                )
            raise
        unit_price = item.unit_price or 0
        amount = round(item.quantity * unit_price, 2)
        total_amount = round(total_amount + amount, 2)
        preview_items.append(
            {
                "material_id": material.get("id"),
                "material_name": material.get("name"),
                "material_code": material.get("code"),
                "unit": material.get("unit"),
                "quantity": item.quantity,
                "unit_price": unit_price,
                "amount": amount,
                "remark": item.remark,
            }
        )
        payload_items.append(
            {
                "materialId": material.get("id"),
                "quantity": item.quantity,
                "unitPrice": unit_price,
                "remark": item.remark,
            }
        )

    supplier = None
    if args.supplier_id:
        try:
            supplier = await context.business.get(
                f"/suppliers/{quote(args.supplier_id, safe='')}", context.authorization
            )
        except BusinessError as error:
            if error.code == "not_found":
                return failure(
                    "supplier_not_found",
                    (
                        f"供应商 ID『{args.supplier_id}』不存在，"
                        "请先调用 list_suppliers 获取有效供应商。"
                    ),
                )
            raise

    reason = (args.remark or "").strip() or "由 AI 助手根据库存情况生成"
    if supplier:
        # 采购申请模型没有供外键，供应商意向写入事由，避免伪造不存在的关联。
        reason = f"{reason}；意向供应商：{supplier.get('name')}（{supplier.get('id')}）"
    material_names = "、".join(str(item["material_name"]) for item in preview_items)
    title = f"AI 助手采购申请（{material_names}）"[:80]
    preview = {
        "title": title,
        "reason": reason,
        "supplier_id": supplier.get("id") if supplier else None,
        "supplier_name": supplier.get("name") if supplier else None,
        "items": preview_items,
        "total_amount": total_amount,
    }
    payload = {"title": title, "reason": reason, "items": payload_items}
    # 回执元数据只供确认执行链路使用，下划线前缀字段不会转发给业务接口。
    payload.update(
        {
            "_receipt_action": "create_purchase_request",
            "_receipt_label": "创建采购申请",
            "_source_scope": "POST /purchase-requests",
        }
    )
    # _write_payload 只供运行时暂存，不会作为工具结果回填给模型。
    return success({"draft": preview, "_write_payload": payload})


async def decide_purchase_request(
    args: DecideRequest, context: ToolContext
) -> dict[str, Any]:
    """校验申请状态与审批权限后生成审批草案；真正审批留到用户确认之后。"""
    request_no = args.request_no.strip()
    action = args.action.strip()
    comment = (args.comment or "").strip()
    if action == "reject" and not comment:
        return failure("invalid_arguments", "驳回采购申请时必须填写处理意见。")
    required = APPROVAL_APPROVE if action == "approve" else APPROVAL_REJECT
    if required not in context.permissions:
        return failure(
            "forbidden_tool",
            "当前账号无审批权限，请使用具备审批通过或驳回权限的账号。",
        )
    try:
        request = await context.business.get(
            f"/purchase-requests/by-no/{quote(request_no, safe='')}",
            context.authorization,
        )
    except BusinessError as error:
        if error.code == "not_found":
            return failure(
                "request_not_found",
                f"未找到采购申请『{request_no}』，请确认单号后再生成审批草案。",
            )
        raise

    status = str(request.get("status") or "")
    if status != "submitted":
        label = REQUEST_STATUS_LABELS.get(status, status)
        return failure(
            "invalid_state",
            f"采购申请 {request_no} 当前状态为『{label}』，只有待审批申请可以审批。",
        )
    applicant_id = str(request.get("applicantId") or "")
    if applicant_id and applicant_id == context.user_id:
        return failure("forbidden_tool", "申请人不能审批自己的采购申请。")

    action_label = "审批通过" if action == "approve" else "驳回申请"
    preview = {
        "request_id": request.get("id"),
        "request_no": request.get("requestNo") or request_no,
        "title": request.get("title"),
        "applicant": (request.get("applicant") or {}).get("displayName"),
        "total_amount": _to_float(request.get("totalAmount")),
        "status": status,
        "status_label": REQUEST_STATUS_LABELS.get(status, status),
        "action": action,
        "action_label": action_label,
        "comment": comment or ("审批通过" if action == "approve" else ""),
    }
    payload = {
        "requestId": request.get("id"),
        "requestNo": preview["request_no"],
        "action": action,
        "comment": preview["comment"],
        "_receipt_action": f"{action}_purchase_request",
        "_receipt_label": action_label,
        "_source_scope": (
            f"POST /purchase-requests/{{id}}/"
            f"{'approve' if action == 'approve' else 'reject'}"
        ),
    }
    # _write_payload 在签发确认凭证时暂存，不随工具结果返回给模型。
    return success({"draft": preview, "_write_payload": payload})


async def remember_user_memory(
    args: MemoryRememberRequest, context: ToolContext
) -> dict[str, Any]:
    """仅当用户明确要求记住时写入长期记忆，关闭开关或匿名访问一律拒绝。"""
    if not context.user_id:
        return failure("unauthorized", "请先登录后再保存长期记忆。")
    if not context.memory_enabled or context.memories is None or context.memory_provider is None:
        return failure("memory_disabled", "长期记忆当前不可用或已被关闭。")
    try:
        item = await context.memories.create(
            context.user_id,
            kind=args.kind,
            content=args.content,
            provider=context.memory_provider,
            source="agent",
            thread_id=context.thread_id,
            run_id=context.run_id,
            automatic=True,
        )
    except PermissionError:
        return failure("memory_disabled", "长期记忆已关闭，本次内容没有保存。")
    except ValueError as error:
        return failure("invalid_memory", str(error), owner="user")
    return success(
        {
            "id": item["id"],
            "kind": item["kind"],
            "kind_label": item["kind_label"],
            "content": item["content"],
        }
    )


async def request_human_handoff(
    args: HumanHandoffRequest, context: ToolContext
) -> dict[str, Any]:
    """把转人工请求交给图节点创建记录并中断；工具本身不写业务表。"""
    if not context.user_id:
        return failure("unauthorized", "请先登录后再申请转人工。")
    return success(
        {
            "requested": True,
            "reason": args.reason,
            "summary": args.summary,
        }
    )


# 注册表装配所需的处理器映射，键必须与工具名一致。
HANDLERS = {
    "get_inventory": get_inventory,
    "list_suppliers": list_suppliers,
    "get_purchase_request_status": get_purchase_request_status,
    "get_purchase_order_status": get_purchase_order_status,
    "get_quotation_comparison": get_quotation_comparison,
    "get_invoice_status": get_invoice_status,
    "get_payment_status": get_payment_status,
    "get_inventory_movements": get_inventory_movements,
    "list_pending_approvals": list_pending_approvals,
    "create_purchase_request_draft": create_purchase_request_draft,
    "decide_purchase_request": decide_purchase_request,
    "remember_user_memory": remember_user_memory,
    "request_human_handoff": request_human_handoff,
}
