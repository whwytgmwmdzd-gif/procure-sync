<template>
  <el-container class="layout">
    <el-aside width="220px" class="layout__aside">
      <div class="layout__logo">采购协同</div>
      <el-menu :default-active="activeMenu" router class="layout__menu">
        <el-menu-item index="/dashboard">工作台</el-menu-item>
        <el-menu-item index="/suppliers">供应商管理</el-menu-item>
        <el-menu-item index="/materials">物料管理</el-menu-item>
        <el-menu-item index="/purchase-requests">物料申请</el-menu-item>
        <el-menu-item index="/rfqs">询价单</el-menu-item>
        <el-menu-item index="/quotations">供应商报价</el-menu-item>
        <el-menu-item index="/orders">采购订单</el-menu-item>
        <el-menu-item index="/inventory">采购入库</el-menu-item>
        <el-menu-item index="/invoices">采购发票</el-menu-item>
        <el-menu-item index="/payments">付款录入</el-menu-item>
        <el-menu-item index="/approvals">审批中心</el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="layout__header">
        <span class="layout__title">{{ pageTitle }}</span>
        <div class="layout__actions">
          <span class="layout__user">{{ userStore.user?.displayName || '未登录用户' }}</span>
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
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

/** 顶栏标题：取自当前路由 meta */
const pageTitle = computed(() => (route.meta.title as string | undefined) ?? '采购协同管理系统')
/** 侧边栏高亮项：取当前路由路径 */
const activeMenu = computed(() => route.path)

/** 退出登录并返回登录页 */
function handleLogout(): void {
  userStore.logout()
  router.push({ name: 'login' })
}
</script>

<style scoped>
.layout {
  height: 100%;
}

.layout__aside {
  background-color: #1f2d3d;
  color: #fff;
}

.layout__logo {
  height: 60px;
  line-height: 60px;
  text-align: center;
  font-size: 18px;
  font-weight: 600;
  letter-spacing: 2px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.layout__menu {
  border-right: none;
  background-color: #1f2d3d;
}

.layout__menu :deep(.el-menu-item) {
  color: #c0c8d2;
}

.layout__menu :deep(.el-menu-item.is-active) {
  color: #fff;
  background-color: #409eff;
}

.layout__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background-color: #fff;
  border-bottom: 1px solid #ebeef5;
}

.layout__title {
  font-size: 16px;
  font-weight: 600;
}

.layout__actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.layout__user {
  color: #606266;
}

.layout__main {
  background-color: #f5f7fa;
}
</style>
