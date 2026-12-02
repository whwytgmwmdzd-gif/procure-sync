import type { LoginResponseDto } from '@procure-sync/shared'
import { Injectable } from '@nestjs/common'

import type { LoginDto } from './dto/login.dto'

/** 认证服务：当前仅返回占位令牌，待接入 JWT 与用户校验 */
@Injectable()
export class AuthService {
  /**
   * 账号登录（占位实现）
   * @param _dto 登录参数
   * @returns 占位登录结果
   */
  login(_dto: LoginDto): LoginResponseDto {
    return {
      accessToken: 'placeholder-token',
      tokenType: 'Bearer',
      message: '认证逻辑待实现'
    }
  }
}
