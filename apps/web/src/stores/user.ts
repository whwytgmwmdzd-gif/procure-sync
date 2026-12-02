import type { LoginRequestDto, UserDto } from '@procure-sync/shared'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

const TOKEN_KEY = 'procure_sync_token'
const USER_KEY = 'procure_sync_user'

/** 用户会话状态：当前仅使用本地缓存，待接入真实登录接口后替换 */
export const useUserStore = defineStore('user', () => {
  /** 访问令牌 */
  const token = ref(localStorage.getItem(TOKEN_KEY) ?? '')
  /** 当前用户信息 */
  const user = ref<UserDto | null>(parseUser())

  /** 是否已登录 */
  const isLoggedIn = computed(() => Boolean(token.value))

  /** 解析本地缓存的用户信息 */
  function parseUser(): UserDto | null {
    const raw = localStorage.getItem(USER_KEY)
    if (!raw) {
      return null
    }
    try {
      return JSON.parse(raw) as UserDto
    } catch {
      return null
    }
  }

  /** 保存会话信息到本地缓存 */
  function setSession(accessToken: string, currentUser?: UserDto): void {
    token.value = accessToken
    user.value = currentUser ?? null
    localStorage.setItem(TOKEN_KEY, accessToken)
    if (currentUser) {
      localStorage.setItem(USER_KEY, JSON.stringify(currentUser))
    }
  }

  /**
   * 登录：当前为占位实现，待认证模块接通后调用真实接口
   * @param payload 登录参数
   */
  async function login(payload: LoginRequestDto): Promise<void> {
    const placeholderUser: UserDto = {
      id: 'placeholder',
      username: payload.username,
      displayName: payload.username,
      roleId: 'placeholder',
      status: 'enabled',
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString()
    }
    setSession('placeholder-token', placeholderUser)
  }

  /** 退出登录并清空本地会话 */
  function logout(): void {
    token.value = ''
    user.value = null
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
  }

  return { token, user, isLoggedIn, login, logout }
})
