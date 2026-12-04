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
        meta: { title: '工作台' }
      },
      {
        path: '/suppliers',
        name: 'suppliers',
        component: () => import('@/views/suppliers/SupplierListView.vue'),
        meta: { title: '供应商管理' }
      },
      {
        path: '/materials',
        name: 'materials',
        component: () => import('@/views/materials/MaterialListView.vue'),
        meta: { title: '物料管理' }
      },
      {
        path: '/purchase-requests',
        name: 'purchase-requests',
        component: () => import('@/views/purchase-requests/PurchaseRequestListView.vue'),
        meta: { title: '物料申请' }
      },
      {
        path: '/rfqs',
        name: 'rfqs',
        component: () => import('@/views/rfqs/RfqListView.vue'),
        meta: { title: '询价单' }
      },
      {
        path: '/quotations',
        name: 'quotations',
        component: () => import('@/views/quotations/QuotationListView.vue'),
        meta: { title: '供应商报价' }
      },
      {
        path: '/approvals',
        name: 'approvals',
        component: () => import('@/views/approvals/ApprovalCenterView.vue'),
        meta: { title: '审批中心' }
      },
      {
        path: '/orders',
        name: 'orders',
        component: () => import('@/views/orders/OrderListView.vue'),
        meta: { title: '采购订单' }
      },
      {
        path: '/inventory',
        name: 'inventory',
        component: () => import('@/views/inventory/InventoryView.vue'),
        meta: { title: '采购入库' }
      },
      {
        path: '/invoices',
        name: 'invoices',
        component: () => import('@/views/invoices/InvoiceListView.vue'),
        meta: { title: '采购发票' }
      },
      {
        path: '/payments',
        name: 'payments',
        component: () => import('@/views/payments/PaymentListView.vue'),
        meta: { title: '付款录入' }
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
  document.title = to.meta.title ? `${to.meta.title} - 采购协同管理系统` : '采购协同管理系统'

  if (!to.meta.public && !userStore.isLoggedIn) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.name === 'approvals' && !userStore.canReview) return { name: 'purchase-requests' }

  return true
})

export default router
