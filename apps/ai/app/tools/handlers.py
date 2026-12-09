"""四个业务工具的实现；所有数据访问都经 BusinessAPI 调用 NestJS。"""

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from app.services.business_api import BusinessAPI, BusinessError
from app.tools.models import (
    DraftRequest,
    InventoryQuery,
    PendingApprovalQuery,
    RequestStatusQuery,
    SupplierQuery,
)

# 前端与模型共用的状态中文名，避免各处重复维护。
REQUEST_STATUS_LABELS = {
    "draft": "草稿",
    "submitted": "待审批",
    "approved": "已通过",
    "rejected": "已驳回",
    "ordered": "已下单",
    "received": "已入库",
}


@dataclass
class ToolContext:
    """一次工具调用所需的业务客户端与当前用户凭据。"""

    business: BusinessAPI
    authorization: str
    # 服务端已校验的用户标识与角色，仅用于审计和权限判断。
    user_id: str = ""
    role: str = ""
    # 权限集合在执行层再次校验，防止模型虚构未公开的工具名。
    permissions: frozenset[str] = frozenset()
    # 当前 LangGraph 会话线程，确认凭证用它恢复暂停的图。
    thread_id: str = ""


def success(data: Any) -> dict[str, Any]:
    """统一的成功返回结构，模型和前端无需区分工具。"""
    return {"ok": True, "data": data, "error": None}


def failure(code: str, message: str, data: Any = None) -> dict[str, Any]:
    """统一的失败返回结构，message 必须是可读中文。"""
    return {"ok": False, "data": data, "error": {"code": code, "message": message}}


def _to_float(value: Any) -> float | None:
    """Prisma Decimal 经 JSON 序列化后是字符串，统一转成数字。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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
            "safety_stock": _to_float(item.get("safetyStock")),
            "below_safety": bool(item.get("belowSafety")),
            "shortage": _to_float(item.get("shortage")),
        }
        for item in items
    ]
    # 低于安全库存的物料排在最前，模型和用户都能先看到风险。
    normalized.sort(key=lambda item: (not item["below_safety"], item["code"] or ""))
    return success(
        {
            "items": normalized[:20],
            "count": len(normalized),
            "below_safety_count": sum(1 for item in normalized if item["below_safety"]),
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
    # _write_payload 只供运行时暂存，不会作为工具结果回填给模型。
    return success({"draft": preview, "_write_payload": payload})


# 注册表装配所需的处理器映射，键必须与工具名一致。
HANDLERS = {
    "get_inventory": get_inventory,
    "list_suppliers": list_suppliers,
    "get_purchase_request_status": get_purchase_request_status,
    "list_pending_approvals": list_pending_approvals,
    "create_purchase_request_draft": create_purchase_request_draft,
}
