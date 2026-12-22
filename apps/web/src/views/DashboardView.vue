<template>
  <div class="dashboard" v-loading="loading">
    <section class="hero">
      <div class="hero__content">
        <h1>采购协同工作台</h1>
        <p>查看近期采购需求、订单金额与付款进度。</p>
        <router-link class="hero__entry" to="/">返回采购协同中心 ↗</router-link>
      </div>
      <router-link v-if="userStore.canReview" class="hero__badge" to="/approvals">
        待我审批 <strong>{{ summary?.pendingCount ?? '—' }}</strong><span aria-hidden="true">→</span>
      </router-link>
      <router-link v-else class="hero__badge" to="/purchase-requests">查看采购申请 <span aria-hidden="true">→</span></router-link>
    </section>

    <section class="stats">
      <div v-for="card in statCards" :key="card.label" class="stat-card">
        <span class="stat-card__label">{{ card.label }}</span>
        <span class="stat-card__value">{{ card.value }}</span>
        <span class="stat-card__hint">{{ card.hint }}</span>
      </div>
    </section>

    <el-row :gutter="16" class="dashboard__row">
      <el-col :xs="24" :lg="16">
        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel__header">
              <span>近 7 天采购申请趋势</span>
              <span class="panel__hint">按申请日统计</span>
            </div>
          </template>
          <div class="trend">
            <div v-for="item in summary?.trend ?? []" :key="item.date" class="trend__item">
              <el-tooltip :content="`${item.date}：${item.count} 单 / ${currency.format(item.amount)}`" placement="top">
                <div class="trend__bar-wrap" tabindex="0" role="img" :aria-label="`${item.date}：${item.count} 单，${currency.format(item.amount)}`">
                  <div class="trend__bar" :style="{ height: barHeight(item.count) }" />
                </div>
              </el-tooltip>
              <span class="trend__date">{{ item.date.slice(5) }}</span>
            </div>
          </div>
        </el-card>
      </el-col>

      <el-col :xs="24" :lg="8">
        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel__header">
              <span>申请状态分布</span>
              <span class="panel__hint">全部申请</span>
            </div>
          </template>
          <div class="distribution">
            <div class="distribution__donut" :style="donutStyle">
              <div class="distribution__center">
                <strong>{{ summary?.counts.requests ?? 0 }}</strong>
                <span>总申请</span>
              </div>
            </div>
            <ul class="distribution__legend">
              <li v-for="item in summary?.statusDistribution ?? []" :key="item.status">
                <i :style="{ backgroundColor: statusColor(item.status) }" />
                <span>{{ statusLabel(item.status) }}</span>
                <b>{{ item.count }}</b>
              </li>
              <li v-if="!summary?.statusDistribution.length" class="distribution__empty">暂无数据</li>
            </ul>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card class="panel stage-panel" shadow="never">
      <template #header>
        <div class="panel__header">
          <span>采购流程 · 7 个阶段</span>
          <span class="panel__hint">点击进入对应环节</span>
        </div>
      </template>
      <el-row :gutter="16">
        <el-col v-for="stage in stages" :key="stage.path" :xs="24" :sm="12" :md="8" :xl="6">
          <router-link class="stage-card" :to="stage.path">
            <div class="stage-card__top">
              <span class="stage-card__index">{{ stage.index }}</span>
              <span class="stage-card__count">{{ stage.count }}</span>
            </div>
            <div class="stage-card__title">{{ stage.title }}</div>
            <div class="stage-card__desc">{{ stage.description }}</div>
            <span class="stage-card__link">进入环节 →</span>
          </router-link>
        </el-col>
      </el-row>
    </el-card>

    <el-card class="panel" shadow="never">
      <template #header>
        <div class="panel__header">
          <span>最近采购申请</span>
          <span class="panel__hint">最新 5 条</span>
        </div>
      </template>
      <!-- 由表格组件计算最大高度，内容超出时只滚动表格主体 -->
      <el-table
        class="dashboard__table"
        :data="summary?.latestRequests ?? []"
        max-height="clamp(220px, 34vh, 360px)"
        border
        stripe
        empty-text="暂无采购申请"
      >
        <el-table-column prop="requestNo" label="申请单号" min-width="190" />
        <el-table-column prop="title" label="申请标题" min-width="220" show-overflow-tooltip />
        <el-table-column label="状态" min-width="110">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="金额" min-width="130" align="right">
          <template #default="{ row }">{{ currency.format(row.totalAmount) }}</template>
        </el-table-column>
        <el-table-column label="创建时间" min-width="170">
          <template #default="{ row }">{{ formatTime(row.createdAt) }}</template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { dashboardApi, type DashboardSummary } from '@/api/procurement'
import { useUserStore } from '@/stores/user'

/** 工作台汇总数据 */
const summary = ref<DashboardSummary | null>(null)
/** 加载状态 */
const loading = ref(false)
/** 按当前角色决定是否展示审批操作 */
const userStore = useUserStore()

/** 状态显示文案 */
const statusText: Record<string, string> = {
  draft: '草稿',
  submitted: '待审批',
  approved: '已通过',
  rejected: '已驳回',
  ordered: '已下单',
  received: '已入库',
  invoiced: '已开票',
  paid: '已付款'
}

/** 状态对应的主题色 */
const statusColors: Record<string, string> = {
  draft: '#93a6b4',
  submitted: '#d98b2b',
  approved: '#2f9e7f',
  rejected: '#c94a4a',
  ordered: '#2455a5',
  received: '#2f8f83',
  invoiced: '#2d8ca3',
  paid: '#22a06b'
}

/** 概览卡片 */
const statCards = computed(() => [
  { label: '采购申请', value: summary.value?.counts.requests ?? '—', hint: '含草稿及已流转申请' },
  { label: '采购订单', value: summary.value?.counts.orders ?? '—', hint: '已生成的订单数' },
  {
    label: '订单总金额',
    value: summary.value ? currency.format(summary.value.orderAmount) : '—',
    hint: '全部采购订单'
  },
  {
    label: '已付款金额',
    value: summary.value ? currency.format(summary.value.paidAmount) : '—',
    hint: '已登记付款合计'
  }
])

/** 金额保留到分并按千分位分组，便于与财务单据核对。 */
const currency = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' })

/** 采购流程阶段入口 */
const stages = computed(() => {
  const counts = summary.value?.counts
  return [
    { index: '01', title: '物料申请', description: '提交采购需求与物料明细', count: counts?.requests ?? 0, path: '/purchase-requests' },
    { index: '02', title: '询价单', description: '向供应商发起询价', count: counts?.rfqs ?? 0, path: '/rfqs' },
    { index: '03', title: '供应商报价', description: '录入报价并进行比价', count: counts?.quotations ?? 0, path: '/quotations' },
    { index: '04', title: '采购订单', description: '由选中报价生成订单', count: counts?.orders ?? 0, path: '/orders' },
    { index: '05', title: '采购入库', description: '确认到货并生成库存流水', count: counts?.movements ?? 0, path: '/inventory' },
    { index: '06', title: '采购发票', description: '按订单登记采购发票', count: counts?.invoices ?? 0, path: '/invoices' },
    { index: '07', title: '付款录入', description: '登记付款并回写订单状态', count: counts?.payments ?? 0, path: '/payments' }
  ]
})

/** 状态分布环形图样式 */
const donutStyle = computed(() => {
  const items = summary.value?.statusDistribution ?? []
  const total = items.reduce((sum, item) => sum + item.count, 0)
  if (!total) {
    return { background: '#ebeef5' }
  }
  let offset = 0
  const stops = items.map((item) => {
    const start = (offset / total) * 100
    offset += item.count
    const end = (offset / total) * 100
    return `${statusColor(item.status)} ${start}% ${end}%`
  })
  return { background: `conic-gradient(${stops.join(', ')})` }
})

/**
 * 加载工作台汇总数据
 */
async function loadSummary(): Promise<void> {
  loading.value = true
  try {
    summary.value = await dashboardApi.summary()
  } finally {
    loading.value = false
  }
}

/**
 * 状态文案
 * @param status 后端状态值
 * @returns 中文文案
 */
function statusLabel(status: string): string {
  return statusText[status] ?? status
}

/**
 * 状态颜色
 * @param status 后端状态值
 * @returns 十六进制色值
 */
function statusColor(status: string): string {
  return statusColors[status] ?? '#909399'
}

/**
 * 状态标签类型
 * @param status 后端状态值
 * @returns Element Plus 标签类型
 */
function statusType(status: string): 'success' | 'danger' | 'warning' | 'info' | 'primary' {
  if (status === 'approved' || status === 'paid' || status === 'received') return 'success'
  if (status === 'rejected') return 'danger'
  if (status === 'submitted') return 'warning'
  if (status === 'draft') return 'info'
  return 'primary'
}

/**
 * 计算柱状图高度
 * @param count 当日申请数
 * @returns 百分比高度
 */
function barHeight(count: number): string {
  const max = Math.max(...(summary.value?.trend.map((item) => item.count) ?? []), 1)
  return `${(count / max) * 100}%`
}

/**
 * 格式化时间显示
 * @param value ISO 时间字符串
 * @returns 本地时间文本
 */
function formatTime(value: string): string {
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

onMounted(loadSummary)
</script>

<style scoped>
.dashboard {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.hero {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 22px;
  border: 1px solid var(--ps-line);
  border-radius: var(--ps-radius-lg);
  gap: 18px;
  overflow: hidden;
  background: var(--ps-surface);
  color: var(--ps-ink);
  box-shadow: var(--ps-shadow-sm);
}

.hero::after {
  content: none;
}

.hero h1 {
  margin: 5px 0 4px;
  font-size: clamp(21px, 1.9vw, 26px);
  font-weight: 650;
  letter-spacing: -0.02em;
}

.hero h1::before {
  content: 'WORKSPACE / OVERVIEW';
  display: block;
  margin-bottom: 2px;
  color: var(--ps-mint-strong);
  font: 500 10px/1.4 ui-monospace, monospace;
  letter-spacing: 0.16em;
}

.hero p {
  margin: 0;
  font-size: 13px;
  color: var(--ps-muted);
}

.hero__badge {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 9px 14px;
  border: 1px solid rgba(47, 143, 131, 0.18);
  border-radius: var(--ps-radius-sm);
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  transition: border-color 0.18s ease, background-color 0.18s ease;
}

.hero__badge:hover {
  border-color: var(--ps-mint-strong);
}

.hero__entry { display: inline-block; margin-top: 8px; color: var(--ps-muted); font-size: 12px; border-bottom: 1px solid var(--ps-line); padding-bottom: 2px; }

.hero__entry:hover {
  color: var(--ps-mint-strong);
  border-bottom-color: var(--ps-mint-strong);
}

.stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.stat-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 15px 17px;
  border: 1px solid var(--ps-line);
  border-radius: var(--ps-radius-md);
  background: var(--ps-surface);
  overflow: hidden;
  box-shadow: var(--ps-shadow-sm);
  transition: border-color 0.2s ease, background-color 0.2s ease;
}

.stat-card::before {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: 2px;
  background: var(--ps-mint-strong);
}

.stat-card:hover {
  border-color: var(--ps-mint-strong);
  background: var(--ps-surface-soft);
}

.stat-card__label {
  color: var(--ps-muted);
  font-size: 12px;
  letter-spacing: 0.02em;
}

.stat-card__value {
  color: var(--ps-ink);
  font-size: clamp(19px, 1.7vw, 25px);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
  font-weight: 700;
}

.stat-card__hint {
  color: var(--ps-subtle);
  font-size: 11px;
}

.dashboard__row {
  margin: 0;
  row-gap: 12px;
}

.panel {
  border-radius: var(--ps-radius-md);
}

.panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--ps-ink);
  font-weight: 650;
}

.panel__hint {
  color: var(--ps-subtle);
  font-size: 12px;
  font-weight: 400;
}

.trend {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  height: 174px;
  padding: 8px 4px 0;
}

.trend__item {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  height: 100%;
}

.trend__bar-wrap {
  display: flex;
  flex: 1;
  align-items: flex-end;
  width: 100%;
  border-bottom: 1px solid var(--ps-line);
}

.trend__bar {
  width: 100%;
  border-radius: 6px 6px 2px 2px;
  background: linear-gradient(180deg, #83cbbb, #2c776e);
  transition: height 0.3s ease;
}

.trend__date {
  color: var(--ps-subtle);
  font-size: 11px;
}

.distribution {
  display: flex;
  align-items: center;
  gap: 24px;
  min-height: 174px;
}

.distribution__donut {
  position: relative;
  flex: 0 0 132px;
  width: 132px;
  height: 132px;
  border-radius: 50%;
}

.distribution__center {
  position: absolute;
  inset: 22px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: var(--ps-surface);
}

.distribution__center strong {
  font-size: 24px;
}

.distribution__center span {
  color: var(--ps-subtle);
  font-size: 11px;
}

.distribution__legend {
  flex: 1;
  margin: 0;
  padding: 0;
  list-style: none;
}

.distribution__legend li {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  color: var(--ps-text);
  font-size: 12px;
}

.distribution__legend i {
  width: 9px;
  height: 9px;
  border-radius: 3px;
}

.distribution__legend b {
  margin-left: auto;
  color: var(--ps-ink);
}

.distribution__empty {
  color: var(--ps-subtle);
}

.stage-panel .el-row {
  row-gap: 10px;
}

.stage-card {
  display: block;
  position: relative;
  height: 108px;
  padding: 13px 15px;
  border: 1px solid var(--ps-line);
  border-radius: var(--ps-radius-sm);
  background: var(--ps-surface);
  cursor: pointer;
  transition: background-color 0.18s ease, border-color 0.18s ease;
}

.stage-card:hover, .stage-card:focus-visible {
  border-color: var(--ps-mint-strong);
  background: var(--ps-surface-soft);
}

.stage-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.stage-card__index {
  color: var(--ps-mint-strong);
  font-size: 16px;
  font-weight: 700;
}

.stage-card__count {
  padding: 2px 10px;
  border-radius: 12px;
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
  font-size: 11px;
}

.stage-card__title {
  margin-top: 5px;
  font-size: 14px;
  font-weight: 600;
}

.stage-card__desc {
  margin-top: 2px;
  color: var(--ps-subtle);
  font-size: 11px;
}

.stage-card__link {
  position: absolute;
  right: 15px;
  bottom: 11px;
  color: var(--el-color-primary);
  font-size: 11px;
  font-weight: 600;
}

@media (max-width: 1200px) {
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 768px) {
  .hero {
    padding: 22px;
    align-items: flex-start;
    flex-direction: column;
  }

  .stats {
    gap: 8px;
  }
  .stat-card { padding: 14px; }
  .trend { gap: 4px; }
  .trend__item { min-width: 0; }

  .distribution {
    flex-direction: column;
  }
}
</style>
