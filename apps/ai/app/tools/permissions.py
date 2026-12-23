"""AI 工具权限矩阵：按角色显式授权，未登录一律不开放业务工具。"""

from typing import Any

# 权限点按业务动作命名，新增工具时只需声明所需权限，不在执行层写角色判断。
INVENTORY_READ = "inventory:read"
SUPPLIER_READ = "supplier:read"
SUPPLIER_CREATE = "supplier:create"
MATERIAL_CREATE = "material:create"
PURCHASE_REQUEST_READ = "purchase_request:read"
PURCHASE_REQUEST_CREATE = "purchase_request:create"
PURCHASE_ORDER_CREATE = "purchase_order:create"
ORDER_READ = "order:read"
QUOTATION_READ = "quotation:read"
INVOICE_READ = "invoice:read"
PAYMENT_READ = "payment:read"
APPROVAL_READ = "approval:read"
# 审批写入单独授权，避免只有查看权限的账号通过模型触发通过或驳回。
APPROVAL_APPROVE = "approval:approve"
APPROVAL_REJECT = "approval:reject"
KNOWLEDGE_VIEW = "knowledge:view"
KNOWLEDGE_MANAGE = "knowledge:manage"

# 申请人能力与采购页面保持一致：可查库存、供应商和本人申请，可发起申请。
APPLICANT_PERMISSIONS = frozenset(
    {
        INVENTORY_READ,
        SUPPLIER_READ,
        PURCHASE_REQUEST_READ,
        PURCHASE_REQUEST_CREATE,
    }
)
# 审批员在申请人能力之外，额外允许查看待审批队列与采购执行进度。
APPROVER_PERMISSIONS = APPLICANT_PERMISSIONS | {
    APPROVAL_READ,
    APPROVAL_APPROVE,
    APPROVAL_REJECT,
    ORDER_READ,
    QUOTATION_READ,
    INVOICE_READ,
    PAYMENT_READ,
}
# 主数据和采购单写操作只授予管理员，普通角色仍可读取业务数据。
ADMIN_PERMISSIONS = APPROVER_PERMISSIONS | {
    SUPPLIER_CREATE,
    MATERIAL_CREATE,
    PURCHASE_ORDER_CREATE,
    KNOWLEDGE_VIEW,
    KNOWLEDGE_MANAGE,
}
# 测试与评估可显式传入全部权限，避免绕过生产角色解析。
ALL_PERMISSIONS = ADMIN_PERMISSIONS

# 角色编码来自 NestJS /auth/session，未登记角色按申请人处理以兼容自定义角色。
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": ADMIN_PERMISSIONS,
    "approver": APPROVER_PERMISSIONS,
}

# 登录会话已经带有 NestJS 按钮权限；映射到 AI 工具权限点，避免自定义角色沿用固定角色矩阵。
NEST_PERMISSION_MAP: dict[str, str] = {
    "inventory:view": INVENTORY_READ,
    "suppliers:view": SUPPLIER_READ,
    "suppliers:create": SUPPLIER_CREATE,
    "materials:create": MATERIAL_CREATE,
    "purchase-requests:view": PURCHASE_REQUEST_READ,
    "purchase-requests:create": PURCHASE_REQUEST_CREATE,
    "rfqs:view": QUOTATION_READ,
    "quotations:view": QUOTATION_READ,
    "orders:view": ORDER_READ,
    "orders:create": PURCHASE_ORDER_CREATE,
    "invoices:view": INVOICE_READ,
    "payments:view": PAYMENT_READ,
    "approvals:view": APPROVAL_READ,
    "approvals:approve": APPROVAL_APPROVE,
    "approvals:reject": APPROVAL_REJECT,
    "knowledge:view": KNOWLEDGE_VIEW,
    "knowledge:manage": KNOWLEDGE_MANAGE,
}


def permissions_for_user(user: dict[str, Any] | None) -> frozenset[str]:
    """把登录用户转换为权限集合；匿名访问返回空集，业务工具不可用。"""
    if not user:
        return frozenset()
    # 服务端会话返回的 permissions 来自当前角色配置，优先于按角色编码写死的回退矩阵。
    if "permissions" in user:
        raw = user.get("permissions")
        if not isinstance(raw, (list, tuple, set, frozenset)):
            return frozenset()
        granted: set[str] = set()
        for code in raw:
            if not isinstance(code, str):
                continue
            mapped = NEST_PERMISSION_MAP.get(code)
            if mapped:
                granted.add(mapped)
            # 审批通过/驳回都隐含查看待办，兼容只配置动作权限的自定义角色。
            if code.startswith("approvals:"):
                granted.add(APPROVAL_READ)
        return frozenset(granted)
    role = str(user.get("role") or "")
    return ROLE_PERMISSIONS.get(role, APPLICANT_PERMISSIONS)
