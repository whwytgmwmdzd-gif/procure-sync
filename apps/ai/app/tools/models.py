"""使用 Pydantic 定义工具参数，避免手写易漂移的 JSON Schema。"""

from pydantic import BaseModel, Field


class InventoryQuery(BaseModel):
    """查询库存时可按物料名称或编码缩小范围。"""

    material_name: str | None = Field(
        default=None,
        max_length=100,
        description="物料名称或编码，支持模糊匹配；不传则返回全部物料结存",
    )


class SupplierQuery(BaseModel):
    """查询供应商档案时可附加关键字。"""

    keyword: str | None = Field(
        default=None,
        max_length=100,
        description="供应商名称或编码关键字；不传则返回全部供应商",
    )


class RequestStatusQuery(BaseModel):
    """按业务单号查询采购申请状态。"""

    request_no: str = Field(
        min_length=1,
        max_length=64,
        description="采购申请单号，例如 PR-20261204103000-123",
    )


class PendingApprovalQuery(BaseModel):
    """查询待审批队列时限制返回条数，避免一次塞满上下文。"""

    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        description="最多返回的待审批申请数量",
    )


class DraftItem(BaseModel):
    """采购申请草稿中的一条物料明细。"""

    material_id: str = Field(
        min_length=1,
        max_length=64,
        description="物料 ID，必须先通过 get_inventory 查询获得",
    )
    quantity: float = Field(
        gt=0,
        le=1000000,
        description="申请数量，必须大于 0",
    )
    unit_price: float | None = Field(
        default=None,
        ge=0,
        le=1000000,
        description="预计单价；未知时留空，服务端按 0 处理",
    )
    remark: str | None = Field(
        default=None,
        max_length=200,
        description="该明细的补充说明",
    )


class DraftRequest(BaseModel):
    """生成采购申请草稿的参数；确认前不会写入业务表。"""

    items: list[DraftItem] = Field(
        min_length=1,
        max_length=20,
        description="至少一条采购明细",
    )
    supplier_id: str | None = Field(
        default=None,
        max_length=64,
        description="意向供应商 ID；采购申请本身不绑定供应商，仅写入申请事由备忘",
    )
    remark: str | None = Field(
        default=None,
        max_length=500,
        description="申请备注或建单原因",
    )
