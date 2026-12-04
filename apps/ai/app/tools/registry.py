"""工具注册表：名称到参数模型、处理器、权限标记与超时的唯一映射。"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.tools.models import DraftRequest, InventoryQuery, RequestStatusQuery, SupplierQuery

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
    timeout: float = 8.0
    # 前端展示用中文短标签，避免把内部函数名直接暴露给用户。
    display: str = ""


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


def build_registry(handlers: dict[str, ToolHandler], timeout: float) -> dict[str, ToolSpec]:
    """集中装配工具，缺处理器时在启动阶段直接报错而不是运行期静默。"""
    specs = [
        ToolSpec(
            name="get_inventory",
            description=(
                "查询物料当前结存、安全库存以及是否低于安全库存阈值。"
                "支持按物料名称或编码模糊匹配；不传物料名称时返回全部物料。"
                "回答库存问题前必须先调用此工具，不要凭知识库猜测数量。"
            ),
            params_model=InventoryQuery,
            handler=handlers["get_inventory"],
            read_only=True,
            confirm_required=False,
            timeout=timeout,
            display="查询库存",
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
            timeout=timeout,
            display="查询供应商",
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
            timeout=timeout,
            display="查询申请状态",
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
            timeout=timeout,
            display="生成采购申请草案",
        ),
    ]
    missing = [spec.name for spec in specs if spec.name not in handlers]
    if missing:
        raise RuntimeError(f"工具缺少处理器：{', '.join(missing)}")
    return {spec.name: spec for spec in specs}
