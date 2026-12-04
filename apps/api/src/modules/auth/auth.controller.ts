import { Body, Controller, Headers, Post } from '@nestjs/common'
import { Public } from '../../common/auth/auth-user'

import { AuthService } from './auth.service'
import { LoginDto } from './dto/login.dto'

/** 认证接口 */
@Controller('auth')
export class AuthController {
  constructor(private readonly authService: AuthService) {}

  /**
   * 账号登录
   * @param dto 登录参数
   * @returns 登录结果
   */
  @Post('login')
  @Public()
  login(@Body() dto: LoginDto) {
    return this.authService.login(dto)
  }

  /** 退出时立即撤销当前会话 */
  @Post('logout')
  logout(@Headers('authorization') authorization: string) {
    return this.authService.logout(authorization)
  }
}
