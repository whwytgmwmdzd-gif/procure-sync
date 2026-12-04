import { Injectable, type CanActivate, type ExecutionContext } from '@nestjs/common'
import { Reflector } from '@nestjs/core'

import { AuthService } from '../../modules/auth/auth.service'
import { IS_PUBLIC_KEY, type AuthUser } from './auth-user'

/** 对业务接口统一验证登录会话 */
@Injectable()
export class AuthGuard implements CanActivate {
  /** 读取公开路由标记并解析服务端会话 */
  constructor(private readonly reflector: Reflector, private readonly auth: AuthService) {}

  /** 业务处理器只能取得通过验证的账号 */
  async canActivate(context: ExecutionContext): Promise<boolean> {
    if (this.reflector.getAllAndOverride(IS_PUBLIC_KEY, [context.getHandler(), context.getClass()])) return true
    const request = context.switchToHttp().getRequest<{ headers: { authorization?: string }; user?: AuthUser }>()
    request.user = await this.auth.authenticate(request.headers.authorization)
    return true
  }
}
