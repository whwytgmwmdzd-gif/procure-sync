"""AI 工具权限矩阵：按角色显式授权，未登录一律不开放业务工具。"""

from typing import Any

# 权限点按业务动作命名，新增工具时只需声明所需权限，不在执行层写角色判断。
INVENTORY_READ = "inventory:read"
SUPPLIER_READ = "supplier:read"
PURCHASE_REQUEST_READ = "purchase_request:read"
PURCHASE_REQUEST_CREATE = "purchase_request:create"
APPROVAL_READ = "approval:read"

# 申请人能力与采购页面保持一致：可查库存、供应商和本人申请，可发起申请。
APPLICANT_PERMISSIONS = frozenset(
    {
        INVENTORY_READ,
        SUPPLIER_READ,
        PURCHASE_REQUEST_READ,
        PURCHASE_REQUEST_CREATE,
    }
)
# 审批员在申请人能力之外，额外允许查看待审批队列。
APPROVER_PERMISSIONS = APPLICANT_PERMISSIONS | {APPROVAL_READ}
# 管理员当前拥有全部已定义权限，后续新增权限点需同步评估。
ADMIN_PERMISSIONS = APPROVER_PERMISSIONS
# 测试与评估可显式传入全部权限，避免绕过生产角色解析。
ALL_PERMISSIONS = ADMIN_PERMISSIONS

# 角色编码来自 NestJS /auth/session，未登记角色按申请人处理以兼容自定义角色。
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": ADMIN_PERMISSIONS,
    "approver": APPROVER_PERMISSIONS,
}


def permissions_for_user(user: dict[str, Any] | None) -> frozenset[str]:
    """把登录用户转换为权限集合；匿名访问返回空集，业务工具不可用。"""
    if not user:
        return frozenset()
    role = str(user.get("role") or "")
    return ROLE_PERMISSIONS.get(role, APPLICANT_PERMISSIONS)
