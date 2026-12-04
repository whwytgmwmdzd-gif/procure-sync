import { createParamDecorator, SetMetadata, type ExecutionContext } from '@nestjs/common'

/** 登录用户信息，供需要身份的业务接口校验权限 */
export interface AuthUser {
  /** 数据库用户 ID */
  id: string
  /** 用于通知及审批展示的姓名 */
  displayName: string
  /** 用户角色编码 */
  role: string
}

/** 标记无需登录即可访问的接口 */
export const IS_PUBLIC_KEY = 'isPublic'
/** 登录与健康检查对未登录访客开放 */
export const Public = () => SetMetadata(IS_PUBLIC_KEY, true)

/** 同一审批池由管理员和审批员共同处理 */
export function canReview(user: AuthUser): boolean {
  return ['admin', 'approver'].includes(user.role)
}

/** 从已验证的请求中读取当前登录用户 */
export const CurrentUser = createParamDecorator(
  (_data: unknown, context: ExecutionContext): AuthUser =>
    context.switchToHttp().getRequest<{ user: AuthUser }>().user
)
