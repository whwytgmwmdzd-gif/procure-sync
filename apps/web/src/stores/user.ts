import type { UserDto } from '@procure-sync/shared'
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
  /** 是否管理员：管理员可见物料下拉配置等管理入口 */
  const isAdmin = computed(() => user.value?.role?.code === 'admin')
  /** 当前角色拥有的按钮级权限编码 */
  const permissions = computed(() => user.value?.role?.permissions ?? [])

  /**
   * 判断当前账号是否拥有指定权限，管理员始终放行
   * @param code 按钮或页面权限编码
   * @returns 是否允许显示或调用
   */
  function can(code: string): boolean {
    return isAdmin.value || permissions.value.includes(code)
  }

  /**
   * 判断当前账号是否拥有任意一个指定权限
   * @param codes 候选权限编码
   * @returns 是否存在可访问权限
   */
  function canAny(codes: string[]): boolean {
    return isAdmin.value || codes.some((code) => permissions.value.includes(code))
  }

  /** 审批动作权限，菜单入口使用 approvals:view */
  const canReview = computed(() => canAny(['approvals:approve', 'approvals:reject']))

  /** 经营全景查看权限：拥有基础工作台查看权限的普通人员也可只读查看 */
  const canViewOperations = computed(() => can('dashboard:view'))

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

  /** 退出登录并清空本地会话 */
  function logout(): void {
    token.value = ''
    user.value = null
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
  }

  return { token, user, isLoggedIn, isAdmin, permissions, can, canAny, canReview, canViewOperations, setSession, logout }
})
