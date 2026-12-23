<template>
  <el-container class="layout">
    <el-aside :width="collapsed ? '72px' : '224px'" class="layout__aside">
      <div class="layout__logo">
        <span class="layout__mark" aria-hidden="true"><el-icon><Box /></el-icon></span>
        <span v-if="!collapsed">采购协同<small>PROCURE SYNC</small></span>
      </div>

      <el-menu :default-active="activeMenu" :collapse="collapsed" router class="layout__menu">
        <el-menu-item-group v-for="group in navigation" :key="group.title" :title="group.title">
          <el-menu-item v-for="item in group.items" :key="item.path" :index="item.path" :aria-label="item.label">
            <el-icon><component :is="item.icon" /></el-icon>
            <template #title>{{ item.label }}</template>
          </el-menu-item>
        </el-menu-item-group>
      </el-menu>

      <button class="layout__collapse" :aria-label="collapsed ? '展开导航' : '收起导航'" type="button" @click="collapsed = !collapsed">
        <el-icon><ArrowLeft v-if="!collapsed" /><ArrowRight v-else /></el-icon>
        <span v-if="!collapsed">收起导航</span>
      </button>
    </el-aside>

    <el-container>
      <el-header class="layout__header">
        <div class="layout__title">
          <div class="layout__switcher">
            <el-icon aria-hidden="true"><Menu /></el-icon>
            <select aria-label="切换业务页面" :value="activeMenu" @change="switchPage">
              <optgroup v-for="group in navigation" :key="group.title" :label="group.title">
                <option v-for="item in group.items" :key="item.path" :value="item.path">{{ item.label }}</option>
              </optgroup>
            </select>
          </div>
          <span class="layout__section">{{ activeGroup }} <span aria-hidden="true">/</span></span> {{ pageTitle }}
        </div>
        <div class="layout__actions">
          <div class="layout__utility">
            <button
              type="button"
              class="layout__theme"
              :aria-label="isDark ? '切换到浅色模式' : '切换到深色模式'"
              :title="isDark ? '切换到浅色模式' : '切换到深色模式'"
              @click="toggleTheme"
            >
              <el-icon><Sunny v-if="isDark" /><Moon v-else /></el-icon>
            </button>
            <router-link class="layout__home" to="/">返回首页</router-link>
          </div>
          <div class="layout__account">
            <div class="layout__user">
              <span class="layout__avatar">{{ displayName.slice(0, 1) }}</span>
              <span class="layout__user-name">{{ displayName }}</span>
            </div>
            <el-button class="layout__logout" link type="primary" @click="handleLogout">退出登录</el-button>
          </div>
        </div>
      </el-header>

      <el-main class="layout__main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup lang="ts">
import {
  ArrowLeft,
  ArrowRight,
  Box,
  ChatDotRound,
  DataAnalysis,
  DataBoard,
  Document,
  DocumentChecked,
  House,
  Menu,
  Money,
  Moon,
  OfficeBuilding,
  Reading,
  Service,
  Setting,
  ShoppingCart,
  Stamp,
  Sunny,
  Tickets,
  Tools,
  UserFilled,
  Wallet
} from '@element-plus/icons-vue'
import { computed, ref, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useTheme } from '@/composables/useTheme'
import { useUserStore } from '@/stores/user'
import { authApi } from '@/api'

/** 路由实例 */
const route = useRoute()
/** 路由器 */
const router = useRouter()
/** 用户状态 */
const userStore = useUserStore()
/** 后台布局提供全局明暗主题入口。 */
const { isDark, toggleTheme } = useTheme()
/** 侧边栏是否收起 */
const collapsed = ref(false)

/** 同一导航项用于桌面侧栏及手机的原生选择器。 */
interface NavItem {
  /** 已有业务路由地址 */
  path: string
  /** 统一显示的业务名称 */
  label: string
  /** 收起桌面侧栏后仍能识别入口的图标 */
  icon: Component
}

/** 导航分组只维护一份，避免窄屏误显示无权访问的入口。 */
const navigation = computed(() => {
  /** 从路由元数据取得标题，避免菜单与页面标题不一致。 */
  function item(path: string, icon: Component): NavItem {
    return { path, label: String(router.resolve(path).meta.title), icon }
  }
  const groups = [
    {
      title: '工作空间',
      items: [
        ...(userStore.can('dashboard:view') ? [item('/dashboard', DataBoard)] : []),
        ...(userStore.can('approvals:view') ? [item('/approvals', Stamp)] : [])
      ]
    },
    {
      title: '基础数据',
      items: [
        ...(userStore.can('suppliers:view') ? [item('/suppliers', OfficeBuilding)] : []),
        ...(userStore.can('materials:view') ? [item('/materials', Box)] : [])
      ]
    },
    {
      title: '采购流程',
      items: [
        ...(userStore.can('purchase-requests:view') ? [item('/purchase-requests', Document)] : []),
        ...(userStore.can('rfqs:view') ? [item('/rfqs', ChatDotRound)] : []),
        ...(userStore.can('quotations:view') ? [item('/quotations', Money)] : []),
        ...(userStore.can('orders:view') ? [item('/orders', ShoppingCart)] : []),
        ...(userStore.can('inventory:view') ? [item('/inventory', House)] : [])
      ]
    },
    {
      title: '知识管理',
      items: [
        ...(userStore.canAny(['knowledge:view', 'knowledge:manage'])
          ? [item('/knowledge', Reading)]
          : [])
      ]
    },
    {
      title: '财务结算',
      items: [
        ...(userStore.can('invoices:view') ? [item('/invoices', Tickets)] : []),
        ...(userStore.can('payments:view') ? [item('/payments', Wallet)] : [])
      ]
    },
    {
      title: '系统管理',
      items: [
        ...(userStore.canAny(['users:view', 'roles:view'])
          ? [item('/users', UserFilled)]
          : []),
        ...(userStore.can('settings:view') ? [item('/material-options', Setting)] : []),
        ...(userStore.isAdmin ? [item('/ai/observability', DataAnalysis)] : []),
        ...(userStore.isAdmin ? [item('/ai/tools', Tools)] : []),
        ...(userStore.isAdmin ? [item('/ai/audit', DocumentChecked)] : []),
        ...(userStore.can('approvals:view') ? [item('/ai/handoffs', Service)] : [])
      ]
    }
  ]
  return groups.filter((group) => group.items.length > 0)
})
/** 顶栏展示当前页面所属分组。 */
const activeGroup = computed(() => navigation.value.find((group) => group.items.some((item) => item.path === route.path))?.title)

/** 手机使用系统菜单切页，不占用表格的横向空间。 */
function switchPage(event: Event): void {
  void router.push((event.target as HTMLSelectElement).value)
}

/** 顶栏标题：取自当前路由 meta */
const pageTitle = computed(() => (route.meta.title as string | undefined) ?? '采购协同管理系统')
/** 侧边栏高亮项：取当前路由路径 */
const activeMenu = computed(() => route.path)
/** 当前用户显示名 */
const displayName = computed(() => userStore.user?.displayName || '未登录')

/**
 * 退出登录并返回登录页
 */
async function handleLogout(): Promise<void> {
  try {
    await authApi.logout()
  } catch {
    // 接口异常时仍应清理本地会话，避免用户被困在已无法使用的登录态中。
  } finally {
    userStore.logout()
    router.push({ name: 'login' })
  }
}
</script>

<style scoped>
.layout {
  height: 100%;
}

.layout__aside {
  position: relative;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--ps-line);
  background: var(--ps-surface);
  color: var(--ps-ink);
  overflow: hidden;
  transition: width 0.2s ease;
  box-shadow: 8px 0 30px -30px rgba(4, 20, 32, 0.42);
}

.layout__logo {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 72px;
  padding: 0 18px;
  border-bottom: 1px solid var(--ps-line-soft);
  font-size: 18px;
  font-weight: 650;
  letter-spacing: 0.04em;
  white-space: nowrap;
}

.layout__logo small { display: block; margin-top: 3px; color: var(--ps-muted); font: 600 10px/1.2 monospace; letter-spacing: .16em; }
.layout__mark {
  display: grid; place-items: center; flex: 0 0 34px; height: 34px; border-radius: 9px;
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong); font-size: 22px;
  box-shadow: inset 0 0 0 1px rgba(47, 143, 131, 0.12);
}

.layout__menu {
  --el-menu-bg-color: transparent;
  --el-menu-text-color: var(--ps-muted);
  --el-menu-hover-bg-color: var(--ps-mint-soft);
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  border-right: none;
  background: transparent;
}

.layout__menu :deep(.el-menu-item-group__title) {
  padding: 16px 18px 6px;
  color: var(--ps-subtle);
  font-size: 11px;
  letter-spacing: 0.12em;
}

.layout__menu :deep(.el-menu-item) {
  height: 42px; line-height: 42px;
  color: var(--ps-text);
  margin: 3px 10px;
  border-radius: 9px;
  transition: background-color 0.18s ease, color 0.18s ease, box-shadow 0.18s ease;
}

.layout__menu :deep(.el-menu-item:hover) {
  background-color: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
}

.layout__menu :deep(.el-menu-item.is-active) {
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong); font-weight: 650;
  box-shadow: inset 3px 0 0 var(--ps-mint-strong);
}
.layout__menu.el-menu--collapse :deep(.el-menu-item-group__title) { display: none; }
.layout__menu.el-menu--collapse { width: 100%; padding-top: 8px; }

.layout__collapse {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 44px;
  border: none;
  border-top: 1px solid var(--ps-line-soft);
  background: transparent;
  color: var(--ps-muted);
  font-size: 12px;
  cursor: pointer;
}

.layout__collapse:hover {
  color: var(--ps-mint-strong);
  background-color: var(--ps-mint-soft);
}

.layout__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 64px;
  padding: 0 24px;
  background-color: color-mix(in srgb, var(--ps-surface) 90%, transparent);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--ps-line);
  box-shadow: 0 10px 28px -30px rgba(8, 32, 48, 0.55);
}

.layout__title {
  display: flex;
  align-items: center;
  gap: 12px;
  color: var(--ps-ink);
  font-size: 15px;
  font-weight: 650;
  letter-spacing: -0.01em;
}

.layout__section {
  display: inline-flex;
  align-items: center;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
  font-size: 12px;
  font-weight: 600;
}
.layout__section span { display: none; }
.layout__switcher { display: none; }

.layout__actions {
  display: flex;
  align-items: center;
  gap: 18px;
}

.layout__utility {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border: 1px solid var(--ps-line);
  border-radius: 12px;
  background: var(--ps-surface-soft);
}

.layout__account {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-left: 18px;
  border-left: 1px solid var(--ps-line-soft);
}

.layout__theme {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--ps-muted);
  cursor: pointer;
  transition: border-color 0.18s ease, color 0.18s ease, background-color 0.18s ease;
}

.layout__theme:hover {
  border-color: var(--ps-mint-strong);
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
}

.layout__theme .el-icon {
  font-size: 17px;
}

.layout__user {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 2px 0;
}

.layout__avatar {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
  font-size: 13px;
  font-weight: 600;
  box-shadow: 0 6px 14px -8px rgba(20, 56, 67, 0.7);
}

.layout__user-name {
  color: var(--ps-text);
  font-size: 13px;
}

.layout__home {
  padding: 7px 12px;
  border: 0;
  border-radius: 8px;
  color: var(--ps-mint-strong);
  background: transparent;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  transition: background-color 0.18s ease, border-color 0.18s ease, color 0.18s ease;
}

.layout__home:hover {
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
}

.layout__logout {
  margin-left: 2px;
}

.layout__main {
  padding: clamp(18px, 2.2vw, 34px);
  background: transparent;
}
.layout__main > :first-child { max-width: 1560px; margin-inline: auto; }

@media (max-width: 760px) {
  .layout__aside, .layout__section, .layout__user-name { display: none; }
  .layout__header { height: 56px; }
  .layout__switcher { position: relative; display: grid; place-items: center; width: 40px; height: 40px; border-radius: 9px; color: var(--ps-mint-strong); background: var(--ps-mint-soft); }
  .layout__switcher select { position: absolute; inset: 0; width: 100%; opacity: 0; cursor: pointer; }
  .layout__switcher:focus-within { outline: 2px solid var(--el-color-primary); }
  .layout__main, .layout__header { padding: 12px; }
  .layout__actions { gap: 6px; }
  .layout__utility { gap: 2px; padding: 2px; }
  .layout__account { gap: 4px; padding-left: 0; border-left: 0; }
  .layout__avatar { display: none; }
  .layout__title { gap: 6px; font-size: 14px; }
  .layout__home { padding: 6px 8px; }
  .layout__logout { margin-left: 0; }
}
</style>
