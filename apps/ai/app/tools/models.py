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


class OrderStatusQuery(BaseModel):
    """查询采购订单时可按下单状态或单号/供应商关键字缩小范围。"""

    keyword: str | None = Field(
        default=None,
        max_length=100,
        description="采购订单号或供应商名称关键字；不传则返回最近的订单",
    )
    status: str | None = Field(
        default=None,
        max_length=32,
        description="订单状态：draft/ordered/confirmed/received；不传则返回全部状态",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        description="最多返回的订单数量",
    )


class QuotationQuery(BaseModel):
    """查询供应商报价时可按询价单、报价单或供应商关键字缩小范围。"""

    keyword: str | None = Field(
        default=None,
        max_length=100,
        description="询价单号、报价单号或供应商名称关键字；不传则返回最近的报价",
    )
    status: str | None = Field(
        default=None,
        max_length=32,
        description="报价状态：submitted/selected/rejected；不传则返回全部状态",
    )
    limit: int = Field(
        default=15,
        ge=1,
        le=30,
        description="最多返回的报价数量",
    )


class InvoiceQuery(BaseModel):
    """查询采购发票时可按发票号、订单号或供应商关键字缩小范围。"""

    keyword: str | None = Field(
        default=None,
        max_length=100,
        description="发票号、采购订单号或供应商名称关键字；不传则返回最近的发票",
    )
    status: str | None = Field(
        default=None,
        max_length=32,
        description="发票状态：issued/partially_paid/paid；不传则返回全部状态",
    )
    limit: int = Field(
        default=15,
        ge=1,
        le=30,
        description="最多返回的发票数量",
    )


class PaymentQuery(BaseModel):
    """查询付款记录时可按付款号、发票号、订单号或供应商关键字缩小范围。"""

    keyword: str | None = Field(
        default=None,
        max_length=100,
        description="付款号、发票号、采购订单号或供应商名称关键字；不传则返回最近的付款",
    )
    method: str | None = Field(
        default=None,
        max_length=16,
        description="付款方式：bank/cash/other；不传则返回全部方式",
    )
    limit: int = Field(
        default=15,
        ge=1,
        le=30,
        description="最多返回的付款记录数量",
    )


class InventoryMovementQuery(BaseModel):
    """查询库存流水时可按物料和出入库类型缩小范围。"""

    material_name: str | None = Field(
        default=None,
        max_length=100,
        description="物料名称、编码或流水备注关键字；不传则返回最近的库存流水",
    )
    type: str | None = Field(
        default=None,
        max_length=16,
        description="流水类型：IN/OUT/ADJUST；不传则返回全部类型",
    )
    limit: int = Field(
        default=15,
        ge=1,
        le=30,
        description="最多返回的库存流水数量",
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


class DecideRequest(BaseModel):
    """生成采购申请审批草案的参数；确认前不会调用审批接口。"""

    request_no: str = Field(
        min_length=1,
        max_length=64,
        description="待审批的采购申请单号，例如 PR-20261204103000-123",
    )
    action: str = Field(
        pattern="^(approve|reject)$",
        description="审批动作：approve 通过，reject 驳回",
    )
    comment: str | None = Field(
        default=None,
        max_length=500,
        description="审批意见；驳回时必须填写具体原因",
    )


class MemoryRememberRequest(BaseModel):
    """用户明确要求记住的长期偏好或事实，不用于模型自行推断。"""

    kind: str = Field(
        description=(
            "记忆类型：preference 偏好、supplier_fact 供应商事实、"
            "profile 画像、topic 常问主题"
        ),
        pattern="^(preference|supplier_fact|profile|topic)$",
    )
    content: str = Field(
        min_length=2,
        max_length=500,
        description="要长期记住的简洁事实；不得包含密钥、密码或个人敏感信息",
    )


class HumanHandoffRequest(BaseModel):
    """Agent 判断无法继续处理时申请转人工。"""

    reason: str = Field(
        default="unresolved",
        description="转人工原因：user_request/complaint/unresolved/tool_issue/other",
        pattern="^(user_request|complaint|unresolved|tool_issue|other)$",
    )
    summary: str = Field(
        min_length=2,
        max_length=1000,
        description="给人工客服的上下文摘要，说明已尝试什么、还缺什么",
    )
