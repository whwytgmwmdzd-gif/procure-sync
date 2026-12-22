"""供应商多轮草稿的确定性合并、缺失提示和确认门禁。"""

from app.services.write_drafts import (
    confirmation_is_explicit,
    duplicate_supplier_codes,
    merge_supplier_slots,
    supplier_missing_fields,
    supplier_preview_markdown,
    supplier_question,
)
from app.services.write_operations import (
    MATERIAL_BATCH_OPERATION,
    PURCHASE_ORDER_CREATE_OPERATION,
    get_operation,
)


def test_supplier_slots_merge_across_turns_without_resubmitting_history():
    """第二轮只提交第二家的字段时，第一轮数据仍保留。"""
    first = merge_supplier_slots(
        [],
        2,
        [{"index": 1, "code": "SUP-001", "name": "华北机电"}],
    )
    second = merge_supplier_slots(
        first,
        2,
        [{"index": 2, "code": "SUP-002", "name": "滨海轴承"}],
    )
    assert second[0]["code"] == "SUP-001"
    assert second[1]["name"] == "滨海轴承"
    assert supplier_missing_fields(second) == []


def test_missing_fields_and_duplicate_codes_are_reported_per_supplier():
    """缺必填项、邮箱格式错误和重复编码都应在写库前指出。"""
    slots = merge_supplier_slots(
        [],
        2,
        [
            {"index": 1, "code": "SUP-001", "name": "华北机电", "email": "bad"},
            {"index": 2, "code": "SUP-001"},
        ],
    )
    missing = supplier_missing_fields(slots)
    assert missing == [
        {
            "index": 1,
            "fields": ["email"],
            "labels": ["邮箱格式不正确"],
        },
        {
            "index": 2,
            "fields": ["name"],
            "labels": ["名称"],
        },
    ]
    assert duplicate_supplier_codes(slots) == ["SUP-001"]
    question = supplier_question(2, slots, missing, ["SUP-001"])
    assert "第 1 家缺邮箱格式不正确" in question
    assert "第 2 家缺名称" in question


def test_complete_draft_produces_stable_preview_without_model_rewrite():
    """完整字段按槽位生成固定表格，状态默认展示为启用。"""
    slots = merge_supplier_slots(
        [],
        1,
        [{"index": 1, "code": "SUP-001", "name": "华北机电"}],
    )
    preview = supplier_preview_markdown(slots)
    assert "| 1 | SUP-001 | 华北机电 |" in preview
    assert "| 启用 |" in preview
    assert "回复“确认创建”" in supplier_question(1, slots, [], [])


def test_only_explicit_positive_language_can_confirm_write():
    """普通询问与否定表达不能触发生成，明确肯定表达才允许写入。"""
    assert confirmation_is_explicit("可以创建吧")
    assert confirmation_is_explicit("确认创建")
    assert not confirmation_is_explicit("可以怎么创建？")
    assert not confirmation_is_explicit("先不创建了")


def test_material_operation_reuses_generic_validation_and_preview():
    """物料只增加字段规范，不复制另一套草稿状态机。"""
    spec = get_operation(MATERIAL_BATCH_OPERATION)
    items = [
        {"index": 1, "code": "MAT-001", "name": "抗磨液压油", "unit": ""},
    ]
    missing = spec.missing_fields(items)
    assert missing[0]["fields"] == ["unit"]
    items[0]["unit"] = "桶"
    assert spec.missing_fields(items) == []
    assert "| MAT-001 | 抗磨液压油 |" in spec.preview_markdown(items)
    assert spec.api_payload(items)["materials"][0]["unit"] == "桶"


def test_purchase_order_operation_validates_nested_lines_and_builds_payload():
    """采购单复用同一草稿内核，只额外校验供应商和嵌套明细。"""
    spec = get_operation(PURCHASE_ORDER_CREATE_OPERATION)
    order = {
        "index": 1,
        "supplier_id": "supplier-1",
        "lines": [{"material_id": "material-1", "quantity": "0", "unit_price": "10"}],
    }
    assert spec.missing_fields([order])[0]["fields"] == ["lines"]
    order["lines"][0]["quantity"] = "2"
    assert spec.missing_fields([order]) == []
    assert "| 1 | supplier-1 |" in spec.preview_markdown([order])
    payload = spec.api_payload([order])
    assert payload["supplierId"] == "supplier-1"
    assert payload["items"][0]["quantity"] == 2.0
