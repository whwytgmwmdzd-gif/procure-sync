import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

import MainLayout from '@/layouts/MainLayout.vue'
import { useUserStore } from '@/stores/user'

// 业务路由表：按采购流程顺序挂载各阶段页面
const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { title: '登录', public: true }
  },
  {
    path: '/ai',
    name: 'ai-chat',
    component: () => import('@/views/AiChatView.vue'),
    meta: { title: 'AI 问答' }
  },
  {
    path: '/',
    name: 'home',
    component: () => import('@/views/operations/OperationsView.vue'),
    meta: { title: '采购协同中心' }
  },
  {
    path: '/operations',
    redirect: '/'
  },
  {
    path: '/admin',
    component: MainLayout,
    redirect: '/dashboard',
    children: [
      {
        path: '/dashboard',
        name: 'dashboard',
        component: () => import('@/views/DashboardView.vue'),
        meta: { title: '工作台', permission: 'dashboard:view' }
      },
      {
        path: '/suppliers',
        name: 'suppliers',
        component: () => import('@/views/suppliers/SupplierListView.vue'),
        meta: { title: '供应商管理', permission: 'suppliers:view' }
      },
      {
        path: '/materials',
        name: 'materials',
        component: () => import('@/views/materials/MaterialListView.vue'),
        meta: { title: '物料管理', permission: 'materials:view' }
      },
      {
        path: '/material-options',
        name: 'material-options',
        component: () => import('@/views/settings/MaterialOptionConfigView.vue'),
        meta: { title: '物料选项配置', permission: 'settings:view' }
      },
      {
        path: '/ai/observability',
        name: 'ai-observability',
        component: () => import('@/views/observability/ObservabilityView.vue'),
        meta: { title: 'AI 运行观测', adminOnly: true }
      },
      {
        path: '/ai/tools',
        name: 'ai-tools',
        component: () => import('@/views/tools/ToolCenterView.vue'),
        meta: { title: 'AI 工具与回执', adminOnly: true }
      },
      {
        path: '/ai/audit',
        name: 'ai-audit',
        component: () => import('@/views/tools/ToolAuditView.vue'),
        meta: { title: 'AI 工具审计', adminOnly: true }
      },
      {
        path: '/ai/handoffs',
        name: 'ai-handoffs',
        component: () => import('@/views/handoffs/HandoffQueueView.vue'),
        // 沿用审批查看权限作为人工客服入口，管理员始终可跨部门处理。
        meta: { title: '转人工处理', permissionsAny: ['approvals:view'] }
      },
      {
        path: '/knowledge',
        name: 'knowledge',
        component: () => import('@/views/knowledge/KnowledgeManagementView.vue'),
        meta: {
          title: '知识库管理',
          permissionsAny: ['knowledge:view', 'knowledge:manage']
        }
      },
      {
        path: '/users',
        name: 'users',
        component: () => import('@/views/settings/UserManagementView.vue'),
        meta: {
          title: '人员管理',
          permissionsAny: ['users:view', 'roles:view']
        }
      },
      {
        path: '/purchase-requests',
        name: 'purchase-requests',
        component: () => import('@/views/purchase-requests/PurchaseRequestListView.vue'),
        meta: { title: '物料申请', permission: 'purchase-requests:view' }
      },
      {
        path: '/rfqs',
        name: 'rfqs',
        component: () => import('@/views/rfqs/RfqListView.vue'),
        meta: { title: '询价单', permission: 'rfqs:view' }
      },
      {
        path: '/quotations',
        name: 'quotations',
        component: () => import('@/views/quotations/QuotationListView.vue'),
        meta: { title: '供应商报价', permission: 'quotations:view' }
      },
      {
        path: '/approvals',
        name: 'approvals',
        component: () => import('@/views/approvals/ApprovalCenterView.vue'),
        meta: { title: '审批中心', permission: 'approvals:view' }
      },
      {
        path: '/orders',
        name: 'orders',
        component: () => import('@/views/orders/OrderListView.vue'),
        meta: { title: '采购订单', permission: 'orders:view' }
      },
      {
        path: '/inventory',
        name: 'inventory',
        component: () => import('@/views/inventory/InventoryView.vue'),
        meta: { title: '采购入库', permission: 'inventory:view' }
      },
      {
        path: '/invoices',
        name: 'invoices',
        component: () => import('@/views/invoices/InvoiceListView.vue'),
        meta: { title: '采购发票', permission: 'invoices:view' }
      },
      {
        path: '/payments',
        name: 'payments',
        component: () => import('@/views/payments/PaymentListView.vue'),
        meta: { title: '付款录入', permission: 'payments:view' }
      }
    ]
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/views/NotFoundView.vue'),
    meta: { title: '页面不存在', public: true }
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// 全局前置守卫：未登录访问业务页面时跳转登录页
router.beforeEach((to) => {
  const userStore = useUserStore()
  // 独立 AI 页不附带业务系统标题，保持单向入口和独立产品体验。
  document.title = to.name === 'ai-chat'
    ? '采购协同 AI 问答'
    : to.meta.title
      ? `${to.meta.title} - 采购协同管理系统`
      : '采购协同管理系统'

  if (!to.meta.public && !userStore.isLoggedIn) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.meta.adminOnly && !userStore.isAdmin) return { name: 'home' }
  const permission = to.meta.permission as string | undefined
  if (permission && !userStore.can(permission)) return { name: 'home' }
  const permissionsAny = to.meta.permissionsAny as string[] | undefined
  if (permissionsAny && !userStore.canAny(permissionsAny)) return { name: 'home' }

  return true
})

export default router
