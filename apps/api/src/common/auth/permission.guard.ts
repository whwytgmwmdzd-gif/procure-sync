import { ForbiddenException, Injectable, SetMetadata, type CanActivate, type ExecutionContext } from '@nestjs/common'
import { Reflector } from '@nestjs/core'

import { canPermission, type AuthUser } from './auth-user'

/** 路由所需的按钮级权限元数据键 */
export const PERMISSION_KEY = 'requiredPermission'
/** 路由任一满足即可的权限元数据键 */
export const ANY_PERMISSION_KEY = 'requiredAnyPermission'

/** 为控制器方法声明访问所需的权限编码 */
export const RequirePermission = (permission: string) => SetMetadata(PERMISSION_KEY, permission)

/** 为控制器方法声明任意一个满足即可的权限编码 */
export const RequireAnyPermission = (...permissions: string[]) =>
  SetMetadata(ANY_PERMISSION_KEY, permissions)

/** 在登录校验之后检查当前角色是否拥有路由声明的权限 */
@Injectable()
export class PermissionGuard implements CanActivate {
  /** 注入元数据读取器 */
  constructor(private readonly reflector: Reflector) {}

  /** 未声明权限的接口保持原行为，声明后按角色按钮权限放行 */
  canActivate(context: ExecutionContext): boolean {
    const permission = this.reflector.getAllAndOverride<string>(PERMISSION_KEY, [
      context.getHandler(),
      context.getClass()
    ])
    const anyPermissions = this.reflector.getAllAndOverride<string[]>(ANY_PERMISSION_KEY, [
      context.getHandler(),
      context.getClass()
    ])
    if (!permission && !anyPermissions?.length) return true

    const user = context.switchToHttp().getRequest<{ user?: AuthUser }>().user
    if (!user) throw new ForbiddenException('当前账号没有执行该操作的权限')
    if (permission && !canPermission(user, permission)) {
      throw new ForbiddenException('当前账号没有执行该操作的权限')
    }
    if (anyPermissions?.length && !anyPermissions.some((item) => canPermission(user, item))) {
      throw new ForbiddenException('当前账号没有执行该操作的权限')
    }
    return true
  }
}
