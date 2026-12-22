"""写操作声明式规范：只描述业务差异，通用草稿状态机由 write_drafts 维护。"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from app.tools.permissions import (
    MATERIAL_CREATE,
    PURCHASE_ORDER_CREATE,
    SUPPLIER_CREATE,
)

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class OperationSpec:
    """一组写操作的字段、接口和展示规则。"""

    key: str
    label: str
    permission: str
    endpoint: str
    fields: dict[str, str]
    required_fields: tuple[str, ...]
    preview_fields: tuple[tuple[str, str], ...]
    object_label: str
    item_unit: str = "项"
    max_items: int = 20
    validator: Callable[[dict[str, Any]], list[str]] | None = None
    preview_builder: Callable[[list[dict[str, Any]]], str] | None = None
    payload_builder: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None

    def missing_fields(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """按槽位计算缺失字段，供模型只追问真正缺少的内容。"""
        missing: list[dict[str, Any]] = []
        for item in items:
            fields = [field for field in self.required_fields if not item.get(field)]
            if self.validator:
                fields.extend(self.validator(item))
            fields = list(dict.fromkeys(fields))
            if fields:
                missing.append(
                    {
                        "index": item["index"],
                        "fields": fields,
                        "labels": [
                            (
                                f"{self.fields[field]}格式不正确"
                                if field in {"email", "safety_stock"}
                                else self.fields.get(field, field)
                            )
                            for field in fields
                        ],
                    }
                )
        return missing

    def preview_markdown(self, items: list[dict[str, Any]]) -> str:
        """使用固定字段生成可审计预览，避免模型改写用户提供的数据。"""
        if self.preview_builder:
            return self.preview_builder(items)
        headers = ["序号", *(label for _, label in self.preview_fields)]
        lines = [
            f"| {' | '.join(headers)} |",
            f"| {' | '.join('---' for _ in headers)} |",
        ]
        for item in items:
            values = [str(item["index"])]
            for key, _ in self.preview_fields:
                value = item.get(key)
                if key == "status":
                    value = "停用" if value == "disabled" else "启用"
                values.append("" if value is None else str(value))
            lines.append(f"| {' | '.join(values)} |")
        return "\n".join(lines)

    def api_payload(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        """把草稿槽位转换为目标业务接口的稳定载荷。"""
        if self.payload_builder:
            return self.payload_builder(items)
        raise ValueError(f"{self.label}没有配置业务载荷转换器")


def _empty_text(value: Any) -> str:
    """把空值统一转换为空字符串，避免模型输出的 null 被当成已填写。"""
    return str(value).strip() if value is not None else ""


def _supplier_validator(item: dict[str, Any]) -> list[str]:
    """校验供应商可选联系信息，避免无效邮箱进入预览和写库。"""
    email = _empty_text(item.get("email"))
    return ["email"] if email and not EMAIL_PATTERN.fullmatch(email) else []


def _material_validator(item: dict[str, Any]) -> list[str]:
    """校验物料安全库存，字符串数字先按十进制解析。"""
    value = item.get("safety_stock")
    if value in (None, ""):
        return []
    try:
        return [] if Decimal(str(value)) >= 0 else ["safety_stock"]
    except (InvalidOperation, ValueError):
        return ["safety_stock"]


def _purchase_order_validator(item: dict[str, Any]) -> list[str]:
    """校验采购单至少包含一条合法明细。"""
    lines = item.get("lines")
    if not isinstance(lines, list) or not lines:
        return ["lines"]
    invalid = False
    for line in lines:
        if not isinstance(line, dict):
            invalid = True
            continue
        if not _empty_text(line.get("material_id")):
            invalid = True
        try:
            if Decimal(str(line.get("quantity"))) <= 0:
                invalid = True
        except (InvalidOperation, ValueError):
            invalid = True
        try:
            if Decimal(str(line.get("unit_price"))) < 0:
                invalid = True
        except (InvalidOperation, ValueError):
            invalid = True
    return ["lines"] if invalid else []


def _purchase_order_preview(items: list[dict[str, Any]]) -> str:
    """采购单先展示表头，再展示每条物料明细。"""
    lines = [
        "| 序号 | 供应商 ID | 预计到货日期 | 明细数 |",
        "| --- | --- | --- | --- |",
    ]
    for item in items:
        order_lines = item.get("lines") if isinstance(item.get("lines"), list) else []
        lines.append(
            "| {index} | {supplier_id} | {expected_date} | {line_count} |".format(
                index=item["index"],
                supplier_id=item.get("supplier_id") or "",
                expected_date=item.get("expected_date") or "",
                line_count=len(order_lines),
            )
        )
    details: list[str] = []
    for item in items:
        for line_index, line in enumerate(item.get("lines") or [], start=1):
            details.append(
                "| {index}.{line_index} | {material_id} | {quantity} | {unit_price} |".format(
                    index=item["index"],
                    line_index=line_index,
                    material_id=line.get("material_id") or "",
                    quantity=line.get("quantity") or "",
                    unit_price=line.get("unit_price") or "",
                )
            )
    if details:
        lines.extend(
            [
                "",
                "| 明细序号 | 物料 ID | 数量 | 单价 |",
                "| --- | --- | --- | --- |",
                *details,
            ]
        )
    return "\n".join(lines)


def _supplier_payload(items: list[dict[str, Any]]) -> dict[str, Any]:
    """供应商批量接口使用 camelCase 字段。"""
    return {
        "suppliers": [
            {
                "code": item.get("code"),
                "name": item.get("name"),
                "contactName": item.get("contact_name") or None,
                "contactPhone": item.get("contact_phone") or None,
                "email": item.get("email") or None,
                "address": item.get("address") or None,
                "status": item.get("status") or "enabled",
            }
            for item in items
        ]
    }


def _material_payload(items: list[dict[str, Any]]) -> dict[str, Any]:
    """物料批量接口转换安全库存的数字类型和 camelCase 字段。"""
    return {
        "materials": [
            {
                "code": item.get("code"),
                "name": item.get("name"),
                "spec": item.get("spec") or None,
                "unit": item.get("unit"),
                "category": item.get("category") or None,
                "safetyStock": (
                    float(item["safety_stock"])
                    if item.get("safety_stock") not in (None, "")
                    else None
                ),
                "status": item.get("status") or "enabled",
            }
            for item in items
        ]
    }


def _purchase_order_payload(items: list[dict[str, Any]]) -> dict[str, Any]:
    """采购单只允许一条草稿槽位，并把明细转成业务服务 DTO。"""
    if len(items) != 1:
        raise ValueError("采购单一次只能创建一张")
    item = items[0]
    return {
        "supplierId": item.get("supplier_id"),
        "requestId": item.get("request_id") or None,
        "expectedDate": item.get("expected_date") or None,
        "items": [
            {
                "materialId": line.get("material_id"),
                "materialName": line.get("material_name") or None,
                "materialCode": line.get("material_code") or None,
                "unit": line.get("unit") or None,
                "quantity": float(line.get("quantity")),
                "unitPrice": float(line.get("unit_price")),
                "remark": line.get("remark") or None,
            }
            for line in item.get("lines") or []
        ],
    }


SUPPLIER_BATCH_OPERATION = "supplier_batch_create"
MATERIAL_BATCH_OPERATION = "material_batch_create"
PURCHASE_ORDER_CREATE_OPERATION = "purchase_order_create"


WRITE_OPERATIONS: dict[str, OperationSpec] = {
    SUPPLIER_BATCH_OPERATION: OperationSpec(
        key=SUPPLIER_BATCH_OPERATION,
        label="创建供应商",
        permission=SUPPLIER_CREATE,
        endpoint="/suppliers/batch",
        fields={
            "code": "编码",
            "name": "名称",
            "contact_name": "联系人",
            "contact_phone": "联系电话",
            "email": "邮箱",
            "address": "地址",
            "status": "状态",
        },
        required_fields=("code", "name"),
        object_label="供应商",
        item_unit="家",
        preview_fields=(
            ("code", "编码"),
            ("name", "名称"),
            ("contact_name", "联系人"),
            ("contact_phone", "联系电话"),
            ("status", "状态"),
        ),
        validator=_supplier_validator,
        payload_builder=_supplier_payload,
    ),
    MATERIAL_BATCH_OPERATION: OperationSpec(
        key=MATERIAL_BATCH_OPERATION,
        label="创建物料",
        permission=MATERIAL_CREATE,
        endpoint="/materials/batch",
        fields={
            "code": "编码",
            "name": "名称",
            "spec": "规格型号",
            "unit": "计量单位",
            "category": "分类",
            "safety_stock": "安全库存",
            "status": "状态",
        },
        required_fields=("code", "name", "unit"),
        object_label="物料",
        item_unit="条",
        preview_fields=(
            ("code", "编码"),
            ("name", "名称"),
            ("spec", "规格型号"),
            ("unit", "单位"),
            ("category", "分类"),
            ("safety_stock", "安全库存"),
            ("status", "状态"),
        ),
        validator=_material_validator,
        payload_builder=_material_payload,
    ),
    PURCHASE_ORDER_CREATE_OPERATION: OperationSpec(
        key=PURCHASE_ORDER_CREATE_OPERATION,
        label="创建采购单",
        permission=PURCHASE_ORDER_CREATE,
        endpoint="/orders",
        fields={
            "supplier_id": "供应商 ID",
            "request_id": "采购申请 ID",
            "expected_date": "预计到货日期",
            "lines": "采购明细",
        },
        required_fields=("supplier_id", "lines"),
        object_label="采购单",
        item_unit="张",
        preview_fields=(
            ("supplier_id", "供应商 ID"),
            ("expected_date", "预计到货日期"),
        ),
        max_items=1,
        validator=_purchase_order_validator,
        preview_builder=_purchase_order_preview,
        payload_builder=_purchase_order_payload,
    ),
}


def get_operation(operation: str) -> OperationSpec:
    """只允许注册表内的操作，防止模型请求任意业务接口。"""
    spec = WRITE_OPERATIONS.get(operation)
    if not spec:
        raise KeyError(operation)
    return spec
