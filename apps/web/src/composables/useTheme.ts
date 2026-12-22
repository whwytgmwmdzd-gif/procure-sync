import { computed, readonly, ref } from 'vue'

/** 主题模式只保留明暗两种，避免业务页面处理第三套视觉分支。 */
export type ThemeMode = 'light' | 'dark'

/** 主题选择保存到本地，刷新与重新登录后保持一致。 */
const THEME_STORAGE_KEY = 'procure-sync-theme'

/** 当前主题由模块级状态统一维护，所有页面共享同一结果。 */
const theme = ref<ThemeMode>('light')

/** 初始化只执行一次，避免重复绑定系统主题监听。 */
let initialized = false

/** 用户未主动选择时，跟随系统主题变化。 */
let systemThemeQuery: MediaQueryList | undefined

/** 读取系统主题，非浏览器环境默认亮色。 */
function preferredTheme(): ThemeMode {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

/** 把主题同步到根节点和浏览器原生控件。 */
function applyTheme(nextTheme: ThemeMode, persist: boolean): void {
  theme.value = nextTheme
  document.documentElement.dataset.theme = nextTheme
  document.documentElement.classList.toggle('dark', nextTheme === 'dark')
  document.documentElement.style.colorScheme = nextTheme
  if (persist) localStorage.setItem(THEME_STORAGE_KEY, nextTheme)
}

/** 系统主题变化仅在用户没有显式保存偏好时生效。 */
function handleSystemThemeChange(event: MediaQueryListEvent): void {
  if (!localStorage.getItem(THEME_STORAGE_KEY)) {
    applyTheme(event.matches ? 'dark' : 'light', false)
  }
}

/** 在应用挂载前初始化主题，减少首屏颜色闪烁。 */
export function initializeTheme(): void {
  if (initialized) return
  initialized = true
  const savedTheme = localStorage.getItem(THEME_STORAGE_KEY)
  const initialTheme = savedTheme === 'dark' || savedTheme === 'light' ? savedTheme : preferredTheme()
  applyTheme(initialTheme, false)
  systemThemeQuery = window.matchMedia?.('(prefers-color-scheme: dark)')
  systemThemeQuery?.addEventListener('change', handleSystemThemeChange)
}

/** 页面通过组合式函数读取主题并触发切换。 */
export function useTheme() {
  initializeTheme()
  /** 当前是否为暗色主题。 */
  const isDark = computed(() => theme.value === 'dark')

  /** 切换明暗主题，并持久化用户选择。 */
  function toggleTheme(): void {
    applyTheme(theme.value === 'dark' ? 'light' : 'dark', true)
  }

  /** 明确设置主题，供后续需要直接指定的入口复用。 */
  function setTheme(nextTheme: ThemeMode): void {
    applyTheme(nextTheme, true)
  }

  return {
    theme: readonly(theme),
    isDark,
    toggleTheme,
    setTheme
  }
}
