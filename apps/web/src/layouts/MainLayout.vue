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
          <router-link class="layout__home" to="/">返回首页</router-link>
          <div class="layout__user">
            <span class="layout__avatar">{{ displayName.slice(0, 1) }}</span>
            <span class="layout__user-name">{{ displayName }}</span>
          </div>
          <el-button link type="primary" @click="handleLogout">退出登录</el-button>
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
  DataBoard,
  Document,
  House,
  Menu,
  Money,
  OfficeBuilding,
  ShoppingCart,
  Stamp,
  Tickets,
  Wallet
} from '@element-plus/icons-vue'
import { computed, ref, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useUserStore } from '@/stores/user'
import { authApi } from '@/api'

/** 路由实例 */
const route = useRoute()
/** 路由器 */
const router = useRouter()
/** 用户状态 */
const userStore = useUserStore()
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
  return [
    { title: '工作空间', items: [item('/dashboard', DataBoard), ...(userStore.canReview ? [item('/approvals', Stamp)] : [])] },
    { title: '基础数据', items: [item('/suppliers', OfficeBuilding), item('/materials', Box)] },
    { title: '采购流程', items: [item('/purchase-requests', Document), item('/rfqs', ChatDotRound), item('/quotations', Money), item('/orders', ShoppingCart), item('/inventory', House)] },
    { title: '财务结算', items: [item('/invoices', Tickets), item('/payments', Wallet)] }
  ]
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
  await authApi.logout()
  userStore.logout()
  router.push({ name: 'login' })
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
  background: linear-gradient(165deg, #142d45, #173d52);
  color: #fff;
  overflow: hidden;
  transition: width 0.2s ease;
}

.layout__logo {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 72px;
  padding: 0 20px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  font-size: 18px;
  font-weight: 650;
  letter-spacing: 1px;
  white-space: nowrap;
}

.layout__logo small { display: block; margin-top: 3px; color: #adcad6; font: 600 10px/1.2 monospace; letter-spacing: .16em; }
.layout__mark {
  display: grid; place-items: center; flex: 0 0 34px; height: 34px; border-radius: 9px;
  background: #a0edda; color: #173e51; font-size: 22px;
}

.layout__menu {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  border-right: none;
  background: transparent;
}

.layout__menu :deep(.el-menu-item-group__title) {
  padding: 14px 20px 4px;
  color: #a4c0cf;
  font-size: 12px;
  letter-spacing: 1px;
}

.layout__menu :deep(.el-menu-item) {
  height: 42px; line-height: 42px;
  color: #b8c5da;
  margin: 2px 8px;
  border-radius: 8px;
}

.layout__menu :deep(.el-menu-item:hover) {
  background-color: rgba(96, 165, 250, 0.12);
}

.layout__menu :deep(.el-menu-item.is-active) {
  background: #a0edda;
  color: #153b47; font-weight: 650;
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
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  background: transparent;
  color: #94a3b8;
  font-size: 12px;
  cursor: pointer;
}

.layout__collapse:hover {
  color: #fff;
  background-color: rgba(255, 255, 255, 0.05);
}

.layout__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 64px;
  background-color: #fff;
  border-bottom: 1px solid #e8edf5;
}

.layout__title {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 16px;
  font-weight: 650;
}

.layout__section { color: #607487; font-size: 13px; font-weight: 500; }
.layout__section span { padding-left: 8px; color: #9dadba; }
.layout__switcher { display: none; }

.layout__actions {
  display: flex;
  align-items: center;
  gap: 18px;
}


.layout__user {
  display: flex;
  align-items: center;
  gap: 8px;
}

.layout__avatar {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: #d9f2eb;
  color: #185749;
  font-size: 13px;
}

.layout__user-name {
  color: #334155;
  font-size: 13px;
}

.layout__home { color: #247167; font-size: 13px; white-space: nowrap; }

.layout__main {
  padding: clamp(16px, 2.3vw, 36px);
  background-color: #eff3f6;
}
.layout__main > :first-child { max-width: 1600px; margin-inline: auto; }

@media (max-width: 760px) {
  .layout__aside, .layout__section, .layout__user-name { display: none; }
  .layout__header { height: 54px; }
  .layout__switcher { position: relative; display: grid; place-items: center; width: 40px; height: 40px; border-radius: 8px; color: #174b50; background: #dcf1eb; }
  .layout__switcher select { position: absolute; inset: 0; width: 100%; opacity: 0; cursor: pointer; }
  .layout__switcher:focus-within { outline: 2px solid #2455a5; }
  .layout__main, .layout__header { padding: 12px; }
  .layout__actions { gap: 8px; }
  .layout__avatar { display: none; }
  .layout__title { gap: 6px; font-size: 14px; }
}
</style>
