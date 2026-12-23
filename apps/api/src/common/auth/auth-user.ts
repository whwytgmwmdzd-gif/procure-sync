import { createParamDecorator, SetMetadata, type ExecutionContext } from '@nestjs/common'

/** 登录用户信息，供需要身份的业务接口校验权限 */
export interface AuthUser {
  /** 数据库用户 ID */
  id: string
  /** 用于通知及审批展示的姓名 */
  displayName: string
  /** 用户角色编码 */
  role: string
  /** 用户所属部门，业务行级隔离与知识库授权共用 */
  department?: string
  /** 当前角色拥有的按钮级权限编码 */
  permissions: string[]
}

/** 标记无需登录即可访问的接口 */
export const IS_PUBLIC_KEY = 'isPublic'
/** 登录与健康检查对未登录访客开放 */
export const Public = () => SetMetadata(IS_PUBLIC_KEY, true)

/** 判断当前用户是否拥有指定按钮或页面权限，管理员始终放行 */
export function canPermission(user: AuthUser, permission: string): boolean {
  return user.role === 'admin' || user.permissions.includes(permission)
}

/** 同一审批池由拥有审批动作权限的用户共同处理 */
export function canReview(user: AuthUser): boolean {
  return (
    canPermission(user, 'approvals:approve') ||
    canPermission(user, 'approvals:reject')
  )
}

/** 审批与审计角色可查看全部采购申请；采购专员仅额外查看已通过及后续单据 */
export function canViewAllPurchaseRequests(user: AuthUser): boolean {
  return canPermission(user, 'approvals:view') || canReview(user)
}

/** 从已验证的请求中读取当前登录用户 */
export const CurrentUser = createParamDecorator(
  (_data: unknown, context: ExecutionContext): AuthUser =>
    context.switchToHttp().getRequest<{ user: AuthUser }>().user
)
