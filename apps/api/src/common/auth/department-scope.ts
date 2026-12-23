import { ForbiddenException } from '@nestjs/common'

import { canPermission, type AuthUser } from './auth-user'

/** 允许跨部门查看和管理业务数据的按钮级权限编码。 */
export const ALL_DEPARTMENTS_PERMISSION = 'data:all-departments'
/** 用户或历史数据缺少部门时的兜底归属，避免空值被误判为全员可见。 */
export const DEFAULT_DEPARTMENT = '未分配部门'

/** 清理部门文本，空白值统一视为未配置。 */
export function normalizeDepartment(value?: string | null): string {
  return value?.trim() ?? ''
}

/** 获取当前账号的有效部门；未配置部门时归入默认部门，不放开跨部门范围。 */
export function effectiveDepartment(user: AuthUser): string {
  return normalizeDepartment(user.department) || DEFAULT_DEPARTMENT
}

/** 管理员与显式授权角色可跨部门，其余角色仅能访问所属部门。 */
export function canAccessAllDepartments(user: AuthUser): boolean {
  return user.role === 'admin' || canPermission(user, ALL_DEPARTMENTS_PERMISSION)
}

/** 生成列表查询的部门过滤条件；跨部门账号返回空条件以保留全量数据。 */
export function departmentWhere(user: AuthUser): { department?: string } {
  return canAccessAllDepartments(user) ? {} : { department: effectiveDepartment(user) }
}

/** 单条记录访问前的二次归属校验，不能只依赖列表过滤。 */
export function canAccessDepartment(user: AuthUser, department?: string | null): boolean {
  return (
    canAccessAllDepartments(user) ||
    normalizeDepartment(department) === effectiveDepartment(user)
  )
}

/** 跨部门访问单条记录时抛出明确 403，避免与记录不存在混淆。 */
export function assertDepartmentAccess(
  user: AuthUser,
  department: string | null | undefined,
  resourceLabel: string
): void {
  if (!canAccessDepartment(user, department)) {
    throw new ForbiddenException(`当前账号无权访问其他部门的${resourceLabel}`)
  }
}

/** 解析写入归属部门；普通账号只能写入本部门，跨部门账号可显式指定或沿用原归属。 */
export function resolveWriteDepartment(
  user: AuthUser,
  requestedDepartment?: string | null,
  fallbackDepartment?: string | null
): string {
  const target =
    normalizeDepartment(requestedDepartment) ||
    normalizeDepartment(fallbackDepartment) ||
    effectiveDepartment(user)
  if (!canAccessAllDepartments(user) && target !== effectiveDepartment(user)) {
    throw new ForbiddenException('当前账号只能写入本部门数据')
  }
  return target
}
