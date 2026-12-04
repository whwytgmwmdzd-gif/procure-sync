import type { LoginRequestDto, LoginResponseDto } from '@procure-sync/shared'

import { get, post } from './request'

/** 认证相关接口 */
export const authApi = {
  /** 账号登录 */
  login: (payload: LoginRequestDto) => post<LoginResponseDto>('/auth/login', payload),
  /** 撤销当前设备的登录会话 */
  logout: () => post<void>('/auth/logout')
}

/** 健康检查接口 */
export const healthApi = {
  /** 查询服务与数据库状态 */
  check: () => get<{ status: string; database: string }>('/health')
}
