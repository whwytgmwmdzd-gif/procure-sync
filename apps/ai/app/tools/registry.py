"""工具注册表：名称到参数模型、处理器、权限标记与超时的唯一映射。"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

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
from app.tools.permissions import (
    APPROVAL_READ,
    INVENTORY_READ,
    INVOICE_READ,
    ORDER_READ,
    PAYMENT_READ,
    PURCHASE_REQUEST_CREATE,
    PURCHASE_REQUEST_READ,
    QUOTATION_READ,
    SUPPLIER_READ,
)

# 处理器接收已校验的参数和业务上下文，统一返回 ok/data/error 结构。
ToolHandler = Callable[[BaseModel, Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolSpec:
    """一个可被模型调用的工具及其安全边界。"""

    name: str
    description: str
    params_model: type[BaseModel]
    handler: ToolHandler
    read_only: bool
    confirm_required: bool
    # 调用该工具必须具备的权限点，默认空集表示无需额外授权。
    required_permissions: frozenset[str] = frozenset()
    # 单个工具墙钟超时；读工具可重试，写工具必须由用户确认后才执行。
    timeout: float = 8.0
    # 是否幂等决定运行时能否安全重试；只读查询默认可重试，写工具不可自动重试。
    idempotent: bool = True
    # 首次失败后允许的额外重试次数，0 表示不重试。
    max_retries: int = 0
    # 重试退避基数，使用指数退避；必须与整轮截止时间和工具超时共同约束。
    retry_backoff_seconds: float = 0.0
    # 连续失败达到该次数后短暂熔断，0 表示关闭熔断。
    circuit_failure_threshold: int = 3
    # 熔断后的自动恢复等待秒数，超过后允许一次试探调用。
    circuit_reset_seconds: float = 30.0
    # 前端展示用中文短标签，避免把内部函数名直接暴露给用户。
    display: str = ""
    # 回执里的数据来源接口，便于回答标注出处、排查数据口径。
    source_scope: str = ""
    # 管理员可在工具目录中临时停用工具；停用后不再向模型公开，执行层也会拒绝。
    enabled: bool = True
    # 业务数据范围：department 表示按当前账号部门行级隔离，跨部门授权可见全部。
    data_scope: str = "department"
    # 登录即可使用的自用工具：匿名会话不展示，已登录账号无需额外业务按钮权限。
    login_required: bool = False

    def allowed(self, permissions: frozenset[str], *, authenticated: bool = False) -> bool:
        """权限集合覆盖工具要求时才公开；登录自用工具只判断会话是否已登录。"""
        if self.login_required:
            return authenticated
        return self.required_permissions <= permissions

    def governance(self) -> dict[str, Any]:
        """返回工具目录展示的治理策略，字段名与前端契约保持一致。"""
        return {
            "timeout": self.timeout,
            "idempotent": self.idempotent,
            "max_retries": self.max_retries,
            "retry_backoff_seconds": self.retry_backoff_seconds,
            "circuit_failure_threshold": self.circuit_failure_threshold,
            "circuit_reset_seconds": self.circuit_reset_seconds,
            "data_scope": self.data_scope,
        }


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """把 Pydantic 的 $defs/$ref 展开，兼容不支持引用的模型提供方。"""
    definitions = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        """递归复制并替换本地引用。"""
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                name = ref.rsplit("/", 1)[-1]
                return resolve(definitions.get(name, {}))
            return {key: resolve(value) for key, value in node.items() if key != "$defs"}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    return resolve(schema)


def openai_schema(spec: ToolSpec) -> dict[str, Any]:
    """生成 OpenAI function calling 所需的工具声明。"""
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": _inline_refs(spec.params_model.model_json_schema()),
        },
    }


def build_registry(
    handlers: dict[str, ToolHandler],
    timeout: float,
    disabled: frozenset[str] = frozenset(),
) -> dict[str, ToolSpec]:
    """集中装配工具，缺处理器时在启动阶段直接报错而不是运行期静默。"""
    # 只读工具允许一次快速重试；连续超时/上游失败后熔断 30 秒，避免拖垮整轮对话。
    read_policy = {
        "idempotent": True,
        "max_retries": 1,
        "retry_backoff_seconds": 0.2,
        "circuit_failure_threshold": 3,
        "circuit_reset_seconds": 30.0,
    }
    # 写工具不自动重试；结果未知必须交还用户核对，熔断窗口也比读工具更长。
    write_policy = {
        "idempotent": False,
        "max_retries": 0,
        "retry_backoff_seconds": 0.0,
        "circuit_failure_threshold": 3,
        "circuit_reset_seconds": 60.0,
    }

    def spec_enabled(name: str) -> bool:
        """管理员停用的工具仍保留定义，但不在本轮执行。"""
        return name not in disabled

    specs = [
        ToolSpec(
            name="get_inventory",
            description=(
                "查询物料当前结存、待入库数量、预计结存、安全库存与建议申请量。"
                "创建补库申请时应优先使用计入待入库后的 suggested_purchase，避免重复采购。"
                "支持按物料名称或编码模糊匹配；不传物料名称时返回全部物料。"
                "回答库存问题前必须先调用此工具，不要凭知识库猜测数量。"
            ),
            params_model=InventoryQuery,
            handler=handlers["get_inventory"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({INVENTORY_READ}),
            timeout=timeout,
            display="查询库存",
            source_scope="GET /inventory/summary",
            enabled=spec_enabled("get_inventory"),
            **read_policy,
        ),
        ToolSpec(
            name="list_suppliers",
            description=(
                "列出供应商档案及其启用状态，可按名称或编码关键字筛选。"
                "创建采购申请需要供应商信息时先调用此工具获得有效的 supplier_id。"
            ),
            params_model=SupplierQuery,
            handler=handlers["list_suppliers"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({SUPPLIER_READ}),
            timeout=timeout,
            display="查询供应商",
            source_scope="GET /suppliers",
            enabled=spec_enabled("list_suppliers"),
            **read_policy,
        ),
        ToolSpec(
            name="get_purchase_request_status",
            description=(
                "按采购申请单号查询当前阶段、明细与最近审批记录。"
                "只返回当前登录账号有权限查看的申请。"
            ),
            params_model=RequestStatusQuery,
            handler=handlers["get_purchase_request_status"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({PURCHASE_REQUEST_READ}),
            timeout=timeout,
            display="查询申请状态",
            source_scope="GET /purchase-requests/by-no/{request_no}",
            enabled=spec_enabled("get_purchase_request_status"),
            **read_policy,
        ),
        ToolSpec(
            name="get_purchase_order_status",
            description=(
                "查询采购订单进度，可按订单号、供应商关键字或状态筛选。"
                "返回单号、状态、供应商、金额与预计到货日期；"
                "回答『这单到货没』『哪些订单还没入库』时必须先调用此工具。"
            ),
            params_model=OrderStatusQuery,
            handler=handlers["get_purchase_order_status"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({ORDER_READ}),
            timeout=timeout,
            display="查询订单",
            source_scope="GET /orders",
            enabled=spec_enabled("get_purchase_order_status"),
            **read_policy,
        ),
        ToolSpec(
            name="get_quotation_comparison",
            description=(
                "查询供应商报价并比较价格，可按询价单号、报价单号或供应商关键字筛选。"
                "返回报价金额、状态、有效期、关联订单与当前最低有效报价；"
                "回答『哪家报价最低』『询价进展』时先调用此工具，不要凭制度猜测价格。"
            ),
            params_model=QuotationQuery,
            handler=handlers["get_quotation_comparison"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({QUOTATION_READ}),
            timeout=timeout,
            display="查询报价比价",
            source_scope="GET /quotations",
            enabled=spec_enabled("get_quotation_comparison"),
            **read_policy,
        ),
        ToolSpec(
            name="get_invoice_status",
            description=(
                "查询采购发票及未付余额，可按发票号、订单号、供应商或状态筛选。"
                "返回开票金额、税额、已开票状态与剩余未付金额；"
                "回答『这张发票付了没』『还欠多少』时必须先调用此工具。"
            ),
            params_model=InvoiceQuery,
            handler=handlers["get_invoice_status"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({INVOICE_READ}),
            timeout=timeout,
            display="查询发票",
            source_scope="GET /invoices",
            enabled=spec_enabled("get_invoice_status"),
            **read_policy,
        ),
        ToolSpec(
            name="get_payment_status",
            description=(
                "查询付款记录，可按付款号、发票号、订单号、供应商或付款方式筛选。"
                "返回付款金额、方式、时间及对应发票和订单号；"
                "回答『付了多少』『付款到哪一步』时必须先调用此工具。"
            ),
            params_model=PaymentQuery,
            handler=handlers["get_payment_status"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({PAYMENT_READ}),
            timeout=timeout,
            display="查询付款",
            source_scope="GET /payments",
            enabled=spec_enabled("get_payment_status"),
            **read_policy,
        ),
        ToolSpec(
            name="get_inventory_movements",
            description=(
                "查询最近库存流水，可按物料名称、编码或流水备注以及 IN/OUT/ADJUST 类型筛选。"
                "返回出入库数量、关联单号、操作时间与备注；"
                "回答『最近入库了什么』『为什么库存变了』时先调用此工具。"
            ),
            params_model=InventoryMovementQuery,
            handler=handlers["get_inventory_movements"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({INVENTORY_READ}),
            timeout=timeout,
            display="查询库存流水",
            source_scope="GET /inventory/movements",
            enabled=spec_enabled("get_inventory_movements"),
            **read_policy,
        ),
        ToolSpec(
            name="list_pending_approvals",
            description=(
                "查询当前审批人待处理的采购申请，返回单号、标题、申请人、金额和提交时间。"
                "只有管理员和审批员可以使用；普通申请人没有审批队列权限。"
            ),
            params_model=PendingApprovalQuery,
            handler=handlers["list_pending_approvals"],
            read_only=True,
            confirm_required=False,
            required_permissions=frozenset({APPROVAL_READ}),
            timeout=timeout,
            display="查询待审批",
            source_scope="GET /approvals/pending",
            enabled=spec_enabled("list_pending_approvals"),
            **read_policy,
        ),
        ToolSpec(
            name="create_purchase_request_draft",
            description=(
                "生成采购申请草稿并返回待确认结果，不会直接写入数据库。"
                "items 至少一条，material_id 必须来自 get_inventory 的返回。"
                "用户确认后由 /api/ai/confirm 完成真正创建。"
            ),
            params_model=DraftRequest,
            handler=handlers["create_purchase_request_draft"],
            read_only=False,
            confirm_required=True,
            required_permissions=frozenset({PURCHASE_REQUEST_CREATE}),
            timeout=timeout,
            display="生成采购申请草案",
            source_scope="POST /purchase-requests",
            enabled=spec_enabled("create_purchase_request_draft"),
            **write_policy,
        ),
        ToolSpec(
            name="decide_purchase_request",
            description=(
                "对待审批的采购申请创建通过或驳回草案，不会直接审批。"
                "必须提供 request_no 与 action；驳回时 comment 必填。"
                "用户确认后由 /api/ai/confirm 调用业务审批接口并产出回执。"
            ),
            params_model=DecideRequest,
            handler=handlers["decide_purchase_request"],
            read_only=False,
            confirm_required=True,
            required_permissions=frozenset({APPROVAL_READ}),
            timeout=timeout,
            display="生成审批草案",
            source_scope="POST /purchase-requests/{id}/approve|reject",
            enabled=spec_enabled("decide_purchase_request"),
            **write_policy,
        ),
        ToolSpec(
            name="remember_user_memory",
            description=(
                "当用户明确要求记住个人偏好、供应商事实、画像或常问主题时写入长期记忆。"
                "只在用户原话明确要求记住时调用，不要自行推断或保存密码、密钥、联系方式。"
                "长期记忆按用户隔离，用户关闭开关后调用会失败。"
            ),
            params_model=MemoryRememberRequest,
            handler=handlers["remember_user_memory"],
            read_only=False,
            confirm_required=False,
            # 登录用户自用能力：处理函数内校验 user_id，不额外依赖业务按钮权限。
            required_permissions=frozenset(),
            login_required=True,
            timeout=timeout,
            display="保存长期记忆",
            source_scope="ai.user_memories",
            enabled=spec_enabled("remember_user_memory"),
            **write_policy,
        ),
        ToolSpec(
            name="request_human_handoff",
            description=(
                "当用户明确要求转人工/投诉，或你确认当前工具与知识不足以继续处理时调用。"
                "summary 要写清用户诉求、已查到的事实和仍需人工确认的点；"
                "调用后本轮会挂起等待人工回复，不要继续编造最终答案。"
            ),
            params_model=HumanHandoffRequest,
            handler=handlers["request_human_handoff"],
            read_only=False,
            confirm_required=False,
            # 登录用户即可申请人工介入，处理函数内同样拒绝匿名调用。
            required_permissions=frozenset(),
            login_required=True,
            timeout=timeout,
            display="转人工处理",
            source_scope="ai.handoffs",
            enabled=spec_enabled("request_human_handoff"),
            **write_policy,
        ),
    ]
    missing = [spec.name for spec in specs if spec.name not in handlers]
    if missing:
        raise RuntimeError(f"工具缺少处理器：{', '.join(missing)}")
    return {spec.name: spec for spec in specs}
