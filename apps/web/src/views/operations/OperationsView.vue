<template>
  <main class="operations">
    <header class="operations__header">
      <div class="operations__brand"><span class="operations__eyebrow">PROCURE SYNC / HOME</span><h1>采购协同中心<span>从采购到结算，业务全景可见</span></h1></div>
      <div class="operations__actions">
        <span v-if="userStore.canViewOperations" class="sync-state" :class="{ 'sync-state--error': error }"><i />{{ loading ? '正在更新' : error ? '更新失败' : '30 秒自动更新' }}</span>
        <button
          type="button"
          class="operations__theme"
          :aria-label="isDark ? '切换到浅色模式' : '切换到深色模式'"
          :title="isDark ? '切换到浅色模式' : '切换到深色模式'"
          @click="toggleTheme"
        >
          <svg v-if="isDark" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="4" />
            <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
          </svg>
          <svg v-else viewBox="0 0 24 24" aria-hidden="true">
            <path d="M20 15.5A8.5 8.5 0 0 1 8.5 4 8.5 8.5 0 1 0 20 15.5Z" />
          </svg>
        </button>
        <router-link to="/admin" class="operations__admin" aria-label="进入管理后台" title="进入管理后台">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M4 7h5M15 7h5M4 17h9M19 17h1" />
            <circle cx="12" cy="7" r="2.2" />
            <circle cx="16" cy="17" r="2.2" />
          </svg>
        </router-link>
      </div>
    </header>
    <section v-if="!userStore.canViewOperations" class="member-welcome">
      <span class="ops-kicker">YOUR WORKSPACE</span><h2>{{ userStore.user?.displayName }}，欢迎回来</h2>
      <p>从这里开始采购协作。进入管理后台，提交物料需求、跟进审批并查看业务进度。</p>
    </section>
    <template v-else>
    <div v-if="error" class="operations__error" role="alert">{{ error }}<span v-if="data"> · 当前保留上次成功的数据</span></div>
    <div class="operations__meta"><span>全量业务快照 · <time>{{ snapshotTime }}</time></span><span>金额单位：元 / CNY</span></div>

    <section class="metric-grid" aria-label="采购经营指标">
      <article v-for="metric in metrics" :key="metric.label" class="metric" :class="{ 'metric--warning': metric.warning }">
        <div class="metric__label">{{ metric.label }}<span>{{ metric.index }}</span></div><strong>{{ metric.value }}</strong><p>{{ metric.note }}</p>
      </article>
    </section>

    <div class="operations__primary">
      <section class="ops-panel scene-panel">
        <div class="ops-panel__heading"><div><span class="ops-kicker">WAREHOUSE OVERVIEW</span><h2>三维库存总览</h2></div><span class="ops-pill">{{ data?.metrics.materialCount ?? '—' }} 种在用物料</span></div>
        <div class="scene-filters"><label>查找物料<input v-model="keyword" type="search" placeholder="名称 / 编码 / 分类" /></label><label class="risk-switch"><input v-model="onlyLow" type="checkbox" />只看库存预警</label><span>{{ visibleStock.length }} 项匹配</span></div>
        <div class="scene-layout">
          <WarehouseScene :stock="visibleStock" :selected-id="selectedId" :theme="isDark ? 'dark' : 'light'" @select="selectedId = $event" />
          <aside class="material-inspector" aria-label="物料选择及详情">
            <div v-if="selected" class="material-detail"><span class="ops-kicker">SELECTED MATERIAL</span><h3>{{ selected.name }}</h3><p>{{ selected.code }} · {{ selected.category }}</p><strong>{{ quantity.format(selected.quantity) }} <small>{{ selected.unit }}</small></strong><div :class="{ warning: selected.lowStock }">{{ selected.lowStock ? '低于安全库存' : selected.safetyStock === null ? '未设置安全库存' : '库存正常' }}</div><p>安全库存 {{ selected.safetyStock === null ? '—' : quantity.format(selected.safetyStock) + ' ' + selected.unit }}</p></div>
            <div v-else class="ops-empty">{{ loading ? '正在读取库存…' : '没有符合条件的物料' }}</div>
            <div class="material-list"><button v-for="item in visibleStock" :key="item.id" type="button" :class="{ active: selectedId === item.id }" :aria-pressed="selectedId === item.id" @click="selectedId = item.id"><i :class="{ warning: item.lowStock }" /><span>{{ item.name }}<small>{{ item.code }}</small></span><b>{{ quantity.format(item.quantity) }}<small>{{ item.unit }}</small></b></button></div>
          </aside>
        </div>
        <p class="ops-footnote">绿色：库存正常或未设阈值 · 橙色：库存预警 · 白色：当前选中。三维展示筛选结果前 24 项；结存摘要最多 60 项，预警优先。</p>
      </section>

      <section class="ops-panel risk-panel">
        <div class="ops-panel__heading"><div><span class="ops-kicker">ACTION CENTER</span><h2>业务关注</h2></div><span class="ops-pill">实时快照</span></div>
        <router-link v-for="risk in risks" :key="risk.label" :to="risk.path" class="risk-card"><span :class="['risk-card__icon', risk.tone]">{{ risk.symbol }}</span><div><h3>{{ risk.label }}</h3><p>{{ risk.description }}</p></div><strong>{{ risk.count }}</strong><span aria-hidden="true">↗</span></router-link>
        <div class="settlement"><span>付款覆盖订单金额</span><strong>{{ settlementRatio }}<small>%</small></strong><div class="settlement__track"><span :style="{ width: `${Math.min(Number(settlementRatio), 100)}%` }" /></div><p>累计付款 / 累计订单；不代表应付账款账龄。</p></div>
      </section>
    </div>

    <section class="analysis-grid">
      <article class="ops-panel trend-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">CASH FLOW & PROCUREMENT</span><h2>采购与付款趋势</h2></div><select v-model.number="days" aria-label="趋势统计周期"><option :value="7">近 7 天</option><option :value="30">近 30 天</option><option :value="90">近 90 天</option></select></div><AnalyticsChart :option="trendOption" label="按北京时间自然日统计的订单和登记付款金额趋势" /><p class="ops-footnote">日期筛选仅影响此趋势；付款按登记时间统计，缺失日期补零。</p></article>
      <article class="ops-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">ORDER STATUS</span><h2>订单流转分布</h2></div><router-link to="/orders">查看订单 ↗</router-link></div><AnalyticsChart v-if="data?.orderStatuses.length" :option="statusOption" label="各状态订单数量分布" /><div v-else class="ops-empty chart-empty">{{ loading ? '加载中…' : '暂无订单' }}</div></article>
      <article class="ops-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">SUPPLIER RANKING</span><h2>供应商采购排行</h2></div><span class="ops-pill">TOP 5</span></div><ol v-if="data?.suppliers.length" class="supplier-ranking"><li v-for="(supplier, index) in data.suppliers" :key="supplier.id"><span>{{ String(index + 1).padStart(2, '0') }}</span><div><p>{{ supplier.name }}<strong>{{ money.format(supplier.amount) }}</strong></p><div class="ranking-track"><i :style="{ width: `${supplier.amount / Math.max(data.suppliers[0].amount, 1) * 100}%` }" /></div><small>{{ supplier.orders }} 笔订单</small></div></li></ol><div v-else class="ops-empty chart-empty">暂无供应商订单数据</div></article>
    </section>

    <section class="ops-panel activity-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">APPROVAL ACTIVITY</span><h2>最近审批动态</h2></div><router-link v-if="userStore.can('approvals:view')" to="/approvals">进入审批中心 ↗</router-link><router-link v-else-if="userStore.can('purchase-requests:view')" to="/purchase-requests">查看我的申请 ↗</router-link></div><div v-if="data?.activity.length" class="activity-list"><article v-for="item in data.activity" :key="item.id"><span :class="['activity-dot', { rejected: item.action === 'reject' }]" /><div><p>{{ item.title }}</p><small>{{ item.requestNo }} · {{ item.actor }}{{ item.action === 'approve' ? '审批通过' : '驳回申请' }}</small></div><time>{{ formatDate(item.createdAt) }}</time></article></div><p v-else class="ops-empty">暂无审批动态；申请提交并处理后将在此显示。</p></section>
    </template>
  </main>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isCancel } from 'axios'
import type { OperationsDto } from '@procure-sync/shared'
import type { EChartsCoreOption } from 'echarts/core'
import request from '@/api/request'
import { useTheme } from '@/composables/useTheme'
import { useUserStore } from '@/stores/user'

/** 首页不挂载后台布局，权限仍由服务端复核。 */
const userStore = useUserStore()
/** 首页与后台共用同一个持久化明暗主题。 */
const { isDark, toggleTheme } = useTheme()

/** 三维和图表各自异步分包，普通业务页面不下载可视化引擎。 */
const WarehouseScene = defineAsyncComponent(() => import('@/components/warehouse-scene.vue'))
/** 图表组件单独缓存，不随首页样式修改重新下载整个引擎。 */
const AnalyticsChart = defineAsyncComponent(() => import('@/components/analytics-chart.vue'))

/** 最新成功的服务端快照 */
const data = ref<OperationsDto>()
/** 趋势的北京时间自然日窗口 */
const days = ref(7)
/** 初次及手动加载状态 */
const loading = ref(false)
/** 保留旧数据时明确提示刷新失败 */
const error = ref('')
/** 库存筛选条件 */
const keyword = ref('')
/** 预警筛选开关 */
const onlyLow = ref(false)
/** 列表与三维共享选择 */
const selectedId = ref('')
/** 页面退出或更改日期时取消过时请求 */
let pending: AbortController | undefined
/** 轮询任务在离页时清除 */
let timer: ReturnType<typeof setInterval> | undefined
/** 元级金额显示保留到分 */
const money = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
/** 数量与后端四位小数保持一致 */
const quantity = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 })
/** 图表文字、坐标轴和提示框随明暗主题同步调整。 */
const chartColors = computed(() => isDark.value
  ? { text: '#a7b8bd', axis: '#42616a', split: '#284047', tooltipBg: '#162a31', tooltipBorder: '#38535c', tooltipText: '#edf4f3' }
  : { text: '#61717c', axis: '#d6e0e4', split: '#e6ecef', tooltipBg: '#ffffff', tooltipBorder: '#dfe7eb', tooltipText: '#22313a' })
/** 快照时间为空时不展示虚构数据 */
const snapshotTime = computed(() => data.value ? formatDate(data.value.generatedAt) : '尚未获取数据')
/** 搜索与风险条件同时生效 */
const visibleStock = computed(() => (data.value?.stock ?? []).filter((item) => (!onlyLow.value || item.lowStock) && `${item.code} ${item.name} ${item.category}`.toLowerCase().includes(keyword.value.trim().toLowerCase())))
/** 选中详情来自同一批次库存 */
const selected = computed(() => visibleStock.value.find((item) => item.id === selectedId.value))
/** 无订单时比例定义为零，不产生除零结果 */
const settlementRatio = computed(() => data.value?.metrics.orderAmount ? (data.value.metrics.paidAmount / data.value.metrics.orderAmount * 100).toFixed(1) : '0.0')
/** 经营指标注明累计与余额口径 */
const metrics = computed(() => [
  { index: '01', label: '累计采购订单金额', value: data.value ? `¥ ${money.format(data.value.metrics.orderAmount)}` : '—', note: '含草稿及后续流转订单', warning: false },
  { index: '02', label: '累计已付款', value: data.value ? `¥ ${money.format(data.value.metrics.paidAmount)}` : '—', note: '已登记为付款成功的记录', warning: false },
  { index: '03', label: '已开票未付金额', value: data.value ? `¥ ${money.format(data.value.metrics.outstandingAmount)}` : '—', note: '累计发票金额 − 累计已付款', warning: false },
  { index: '04', label: '库存预警物料', value: data.value ? `${data.value.metrics.lowStockCount} / ${data.value.metrics.materialCount}` : '—', note: '低于安全库存 / 在用物料', warning: Boolean(data.value?.metrics.lowStockCount) }
])
/** 点击提醒进入真实业务处理页面 */
const risks = computed(() => [
  {
    label: '待审批申请',
    description: '全部申请，含本人提交',
    count: data.value?.metrics.pendingRequests ?? '—',
    path: userStore.can('approvals:view')
      ? '/approvals'
      : userStore.can('purchase-requests:view')
        ? '/purchase-requests'
        : '/admin',
    symbol: '审',
    tone: 'mint'
  },
  {
    label: '待入库订单',
    description: '已确认，等待到货验收',
    count: data.value?.metrics.awaitingReceipt ?? '—',
    path: userStore.can('orders:view')
      ? '/orders'
      : userStore.can('inventory:view')
        ? '/inventory'
        : '/admin',
    symbol: '入',
    tone: 'blue'
  },
  {
    label: '逾期到货',
    description: '超过订单预计到货时间',
    count: data.value?.metrics.overdueOrders ?? '—',
    path: userStore.can('orders:view')
      ? '/orders'
      : userStore.can('inventory:view')
        ? '/inventory'
        : '/admin',
    symbol: '!',
    tone: 'amber'
  }
])
/**
 * 将趋势图纵轴金额压缩为短标签，避免窄面板中各刻度互相挤压
 * @param value 坐标轴原始数值
 * @returns 适合图表显示的金额文本
 */
function formatTrendAxisValue(value: number): string {
  if (value === 0) return '0'
  if (Math.abs(value) >= 10000) {
    return `${(value / 10000).toFixed(value % 10000 === 0 ? 0 : 1)}万`
  }
  if (Math.abs(value) >= 1) return Math.round(value).toLocaleString('zh-CN')
  return value.toFixed(2)
}
/** 图表按需显示两条金额序列，提示内容使用安全的画布文本。 */
const trendOption = computed<EChartsCoreOption>(() => ({
  color: ['#1f9d87', '#527dc7'], animationDuration: 300,
  tooltip: { trigger: 'axis', renderMode: 'richText', confine: true, backgroundColor: chartColors.value.tooltipBg, borderColor: chartColors.value.tooltipBorder, textStyle: { color: chartColors.value.tooltipText } },
  legend: { top: 0, right: 2, textStyle: { color: chartColors.value.text }, itemWidth: 14, itemHeight: 3, itemGap: 14 },
  grid: { top: 30, right: 24, bottom: 20, left: 8, containLabel: true },
  xAxis: { type: 'category', data: data.value?.trend.map((row) => row.date.slice(5)) ?? [], boundaryGap: false, axisLine: { lineStyle: { color: chartColors.value.axis } }, axisLabel: { color: chartColors.value.text, fontSize: 10, margin: 8, hideOverlap: true } },
  yAxis: {
    type: 'value',
    minInterval: 1,
    splitNumber: 2,
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: {
      color: chartColors.value.text,
      fontSize: 10,
      margin: 8,
      hideOverlap: true,
      formatter: formatTrendAxisValue
    },
    splitLine: { lineStyle: { color: chartColors.value.split, type: 'dashed' } }
  },
  series: [
    { name: '订单金额', type: 'line', showSymbol: false, areaStyle: { opacity: 0.1 }, data: data.value?.trend.map((row) => row.orderAmount) ?? [] },
    { name: '登记付款', type: 'line', showSymbol: false, data: data.value?.trend.map((row) => row.paidAmount) ?? [] }
  ]
}))
/** 订单状态名称与数据库保持对应 */
const statusNames: Record<string, string> = { draft: '草稿', confirmed: '待入库', received: '已入库', invoiced: '已开票', paid: '已结清' }
/** 环形图同样读取服务端聚合结果 */
const statusOption = computed<EChartsCoreOption>(() => ({
  color: ['#1f9d87', '#527dc7', '#8d74c9', '#d89b42', '#399bb2'],
  tooltip: { trigger: 'item', renderMode: 'richText', confine: true, backgroundColor: chartColors.value.tooltipBg, borderColor: chartColors.value.tooltipBorder, textStyle: { color: chartColors.value.tooltipText } },
  legend: { bottom: 0, textStyle: { color: chartColors.value.text }, itemWidth: 9, itemHeight: 9 },
  series: [{ type: 'pie', radius: ['48%', '70%'], center: ['50%', '43%'], label: { color: chartColors.value.text, formatter: '{c} 单' }, data: (data.value?.orderStatuses ?? []).map((row) => ({ name: statusNames[row.status] ?? row.status, value: row.count })) }]
}))

/** 所有时间明确按北京时间显示，避免客户端时区影响解读。 */
function formatDate(value: string): string { return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) }

/** 新请求取代旧请求，失败保留上一快照并显示陈旧状态。 */
async function refresh(): Promise<void> {
  if (!userStore.canViewOperations) return
  pending?.abort()
  const current = new AbortController(); pending = current; loading.value = true
  try {
    const response = await request.get<OperationsDto>('/dashboard/operations', { params: { days: days.value }, signal: current.signal })
    if (current !== pending) return
    data.value = response.data; error.value = ''
  } catch (failure) {
    if (!isCancel(failure) && current === pending) error.value = '数据更新失败，请检查网络后重试'
  } finally { if (current === pending) loading.value = false }
}

/** 切回前台立即读取；后台页面暂停轮询。 */
function onVisibility(): void { if (!document.hidden) void refresh() }

watch(days, () => void refresh())
watch(visibleStock, (items) => { if (!items.some((item) => item.id === selectedId.value)) selectedId.value = items[0]?.id ?? '' })
onMounted(() => {
  void refresh()
  if (userStore.canViewOperations) timer = setInterval(() => { if (!document.hidden && !loading.value) void refresh() }, 30000)
  document.addEventListener('visibilitychange', onVisibility)
})
onBeforeUnmount(() => {
  pending?.abort(); clearInterval(timer)
  document.removeEventListener('visibilitychange', onVisibility)
})
</script>

<style scoped>
.operations {
  --ops-border: var(--ps-line);
  --ops-muted: var(--ps-muted);
  --ops-surface: var(--ps-surface);
  --ops-text: var(--ps-text);
  --ops-mint-tint: #e6f6f2;
  --ops-blue-tint: #edf3fc;
  --ops-amber-tint: #fff5e5;
  --ops-subtle-line: var(--ps-line-soft);
  --ops-track: var(--ps-surface-muted);
  display: flex;
  height: 100vh;
  height: 100dvh;
  min-height: 0;
  flex-direction: column;
  gap: 10px;
  overflow: hidden;
  padding: 18px 22px;
  color: var(--ops-text);
  background:
    radial-gradient(900px 420px at 100% -15%, rgba(52, 167, 146, .10), transparent 62%),
    linear-gradient(180deg, #fbfcfc 0%, #f3f6f7 100%);
}
.operations__header { display: flex; flex: none; align-items: center; justify-content: space-between; gap: 18px; }
.operations__brand { min-width: 0; }
.operations__eyebrow, .ops-kicker { font: 600 9px/1.55 ui-monospace, monospace; color: var(--ps-mint-strong); letter-spacing: .14em; }
h1 { margin: 3px 0 0; color: var(--ps-ink); font-size: clamp(21px, 2vw, 29px); letter-spacing: .01em; line-height: 1.2; }
h1 span { display: block; margin-top: 5px; color: var(--ops-muted); font-size: 11px; font-weight: 400; letter-spacing: .04em; }
.operations__actions { display: flex; flex: none; align-items: center; gap: 12px; }
.operations__admin, .operations__theme { display: grid; width: 38px; height: 38px; place-items: center; padding: 0; border: 1px solid var(--ps-line); border-radius: 11px; color: var(--ps-muted); background: var(--ps-surface); box-shadow: var(--ps-shadow-sm); transition: border-color .18s ease, color .18s ease, transform .18s ease, box-shadow .18s ease; cursor: pointer; }
.operations__admin svg, .operations__theme svg { width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.7; }
.operations__admin:hover, .operations__theme:hover { color: var(--ps-mint-strong); border-color: var(--ps-mint-strong); box-shadow: var(--ps-shadow-md); }
.sync-state { display: inline-flex; align-items: center; gap: 7px; color: #74838b; font-size: 10px; white-space: nowrap; }
.sync-state i { width: 6px; height: 6px; border-radius: 50%; background: #25a98d; box-shadow: 0 0 0 4px rgba(37, 169, 141, .10); }
.sync-state--error i { background: #d59036; box-shadow: 0 0 0 4px rgba(213, 144, 54, .11); }
.member-welcome { width: min(760px, 100%); margin: auto; padding: clamp(24px, 5vw, 52px); border: 1px solid var(--ops-border); border-radius: 18px; background: var(--ops-surface); box-shadow: 0 24px 55px -42px rgba(26, 54, 64, .5); }
.member-welcome h2 { margin: 8px 0 10px; color: var(--ps-ink); font-size: clamp(22px, 3vw, 34px); }
.member-welcome p { margin: 0; color: var(--ops-muted); line-height: 1.9; }
.operations__meta { display: flex; flex: none; justify-content: space-between; gap: 10px; color: var(--ps-muted); font-size: 10px; }
.operations__error { flex: none; padding: 8px 11px; border: 1px solid #f0d6b3; border-radius: 9px; color: #8a5a20; background: #fff9ef; font-size: 11px; }
.metric-grid { display: grid; flex: none; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.metric { position: relative; min-width: 0; overflow: hidden; padding: 12px 14px; border: 1px solid var(--ops-border); border-radius: 12px; background: var(--ops-surface); box-shadow: 0 10px 25px -24px rgba(20, 50, 60, .45); }
.metric::after { content: ''; position: absolute; right: -22px; bottom: -40px; width: 104px; height: 104px; border: 1px solid rgba(37, 169, 141, .10); border-radius: 50%; box-shadow: 0 0 0 15px rgba(37, 169, 141, .035), 0 0 0 30px rgba(37, 169, 141, .025); }
.metric__label { display: flex; justify-content: space-between; gap: 10px; color: var(--ps-muted); font-size: 11px; }
.metric__label span { color: var(--ps-subtle); font: 10px ui-monospace, monospace; }
.metric strong { display: block; margin: 7px 0 3px; color: var(--ps-ink); font-size: clamp(19px, 1.8vw, 26px); font-variant-numeric: tabular-nums; line-height: 1.25; overflow-wrap: anywhere; }
.metric p { margin: 0; color: var(--ps-subtle); font-size: 10px; }
.metric--warning strong { color: #c97b16; }
.operations__primary { display: grid; flex: 1 1 auto; min-height: 0; grid-template-columns: minmax(0, 2.6fr) minmax(250px, 1fr); gap: 10px; }
.ops-panel { min-width: 0; min-height: 0; padding: 12px; border: 1px solid var(--ops-border); border-radius: 13px; background: var(--ops-surface); box-shadow: 0 16px 34px -32px rgba(20, 50, 60, .5); }
.ops-panel__heading { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.ops-panel__heading h2 { margin: 1px 0 0; color: var(--ps-ink); font-size: 14px; font-weight: 650; line-height: 1.35; }
.ops-panel__heading a { color: var(--ps-mint-strong); font-size: 10px; white-space: nowrap; }
.ops-pill { padding: 3px 7px; border: 1px solid var(--ps-line); border-radius: 999px; color: var(--ps-muted); font-size: 9px; white-space: nowrap; }
.scene-panel { display: flex; flex-direction: column; }
.scene-filters { display: flex; flex: none; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 7px; color: var(--ops-muted); font-size: 10px; }
.scene-filters label { display: flex; align-items: center; gap: 6px; }
.operations input[type=search], .operations select { min-width: 0; padding: 6px 9px; border: 1px solid var(--ps-line); border-radius: 7px; color: var(--ps-text); background: var(--ps-input); font: inherit; font-size: 10px; }
.scene-filters input[type=search] { width: 170px; }
.risk-switch { white-space: nowrap; cursor: pointer; }
.risk-switch input { accent-color: #1d9c85; }
.scene-layout { display: grid; flex: 1 1 auto; min-height: 0; grid-template-columns: minmax(0, 1fr) 190px; gap: 10px; }
.material-inspector { display: flex; min-width: 0; min-height: 0; flex-direction: column; padding-left: 11px; border-left: 1px solid #e7ecee; }
.material-detail { flex: none; padding: 1px 0 8px; }
.material-detail h3 { margin: 4px 0; color: var(--ps-ink); font-size: 14px; overflow-wrap: anywhere; }
.material-detail p { margin: 3px 0; color: var(--ops-muted); font-size: 9px; overflow-wrap: anywhere; }
.material-detail strong { display: block; margin: 7px 0 5px; color: #168b77; font-size: 24px; line-height: 1.2; }
.material-detail strong small { font-size: 10px; font-weight: 400; }
.material-detail > div { color: #168b77; font-size: 10px; }
.material-detail .warning { color: #bf7416; }
.material-list { min-height: 0; overflow-y: auto; }
.material-list button { display: flex; width: 100%; align-items: center; gap: 7px; margin-bottom: 4px; padding: 7px 6px; border: 1px solid transparent; border-radius: 7px; color: var(--ps-text); background: transparent; text-align: left; cursor: pointer; }
.material-list button:hover { background: var(--ps-hover); }
.material-list button.active { border-color: var(--ps-mint-strong); background: var(--ps-mint-soft); }
.material-list button > i { flex: 0 0 6px; height: 6px; border-radius: 50%; background: #35aa8f; }
.material-list button > i.warning { background: #e2a13e; }
.material-list button > span { flex: 1; min-width: 0; overflow-wrap: anywhere; font-size: 10px; }
.material-list small { display: block; margin-top: 2px; color: var(--ps-subtle); font-size: 8px; font-weight: 400; }
.material-list b { color: var(--ps-ink); font-size: 10px; text-align: right; }
.ops-footnote { flex: none; margin: 6px 0 0; color: var(--ps-subtle); font-size: 9px; line-height: 1.55; }
.risk-panel { display: flex; flex-direction: column; overflow: hidden; }
.risk-card { display: flex; flex: 0 0 auto; align-items: center; gap: 9px; margin: 0 -4px; padding: 9px 4px; border-bottom: 1px solid var(--ops-subtle-line); border-radius: 8px; transition: background-color .18s ease; }
.risk-card:hover { background: var(--ps-hover); }
.risk-card__icon { display: grid; width: 32px; height: 32px; flex: 0 0 32px; place-items: center; border-radius: 9px; font-size: 12px; }
.mint { color: var(--ps-mint-strong); background: var(--ops-mint-tint); }
.blue { color: #6a9bd9; background: var(--ops-blue-tint); }
.amber { color: var(--ps-amber); background: var(--ops-amber-tint); }
.risk-card h3 { margin: 0 0 2px; color: var(--ps-text); font-size: 11px; }
.risk-card p { margin: 0; color: var(--ops-muted); font-size: 9px; }
.risk-card strong { margin-left: auto; color: var(--ps-ink); font-size: 21px; }
.risk-card > span:last-child { color: var(--ps-subtle); font-size: 11px; }
.settlement { margin: auto 0 0; padding-top: 10px; border-top: 1px solid var(--ops-subtle-line); }
.settlement > span { color: var(--ops-muted); font-size: 10px; }
.settlement strong { display: block; margin: 4px 0 6px; color: #168b77; font-size: 27px; line-height: 1.15; }
.settlement small { font-size: 13px; }
.settlement p { margin: 6px 0 0; color: var(--ps-subtle); font-size: 9px; line-height: 1.5; }
.settlement__track, .ranking-track { height: 4px; overflow: hidden; border-radius: 999px; background: var(--ops-track); }
.settlement__track span, .ranking-track i { display: block; height: 100%; border-radius: 999px; background: linear-gradient(90deg, #209d86, #67cbb8); }
.analysis-grid { display: grid; flex: 0 0 205px; min-height: 0; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) minmax(0, 1fr); gap: 10px; }
.analysis-grid .ops-panel { display: flex; flex-direction: column; }
.analysis-grid :deep(.analytics-chart) { flex: 1 1 auto; min-height: 90px; height: auto; }
.analysis-grid .ops-footnote { display: none; }
.supplier-ranking { flex: 1; min-height: 0; padding: 0; margin: 0; overflow: hidden; list-style: none; }
.supplier-ranking li { display: flex; gap: 8px; margin: 0 0 5px; }
.supplier-ranking li > span { color: var(--ps-mint-strong); font: 12px/1.6 ui-monospace, monospace; }
.supplier-ranking li > div { flex: 1; min-width: 0; }
.supplier-ranking p { display: flex; justify-content: space-between; gap: 6px; margin: 0 0 3px; font-size: 9px; overflow-wrap: anywhere; }
.supplier-ranking strong { color: #1b8e7b; font-size: 9px; font-weight: 600; white-space: nowrap; }
.supplier-ranking small { display: block; margin-top: 2px; color: var(--ps-subtle); font-size: 8px; }
.ops-empty { padding: 18px 0; color: var(--ps-subtle); font-size: 10px; line-height: 1.7; }
.chart-empty { display: grid; height: 100%; place-items: center; }
.activity-panel { display: flex; flex: 0 0 112px; flex-direction: column; overflow: hidden; }
.activity-panel .ops-panel__heading { flex: none; margin-bottom: 4px; }
.activity-list { display: grid; min-height: 0; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 22px; overflow: hidden; }
.activity-list article { display: flex; align-items: center; gap: 8px; min-height: 0; padding: 6px 3px; border-bottom: 1px solid var(--ops-subtle-line); }
.activity-list article > div { min-width: 0; }
.activity-list p { margin: 0 0 2px; color: var(--ps-text); font-size: 10px; overflow-wrap: anywhere; }
.activity-list small, .activity-list time { color: var(--ps-subtle); font-size: 8px; }
.activity-list time { flex: 0 0 92px; margin-left: auto; text-align: right; line-height: 1.45; }
.activity-dot { width: 6px; height: 6px; flex: 0 0 6px; border-radius: 50%; background: #35aa8f; }
.activity-dot.rejected { background: #dfa042; }
.operations button:focus-visible, .operations select:focus-visible, .operations input:focus-visible, .operations a:focus-visible { outline: 2px solid #50bda9; outline-offset: 2px; }
:global(html[data-theme='dark'] .operations) {
  --ops-mint-tint: #17342f;
  --ops-blue-tint: #172b3e;
  --ops-amber-tint: #3b2d18;
  background:
    radial-gradient(900px 420px at 100% -15%, rgba(76, 191, 166, .08), transparent 62%),
    linear-gradient(180deg, #0d191e 0%, #0b151a 100%);
}
:global(html[data-theme='dark'] .operations__error) { border-color: #5d4928; color: #e8b76d; background: #2a2115; }
:global(html[data-theme='dark'] .operations__admin),
:global(html[data-theme='dark'] .operations__theme) { color: var(--ps-text); }
:global(html[data-theme='dark'] .material-inspector) { border-left-color: var(--ps-line-soft); }
:global(html[data-theme='dark'] .scene-filters input[type='search']) { color-scheme: dark; }
@media (max-height: 980px) {
  .operations { padding: 13px 18px; gap: 8px; }
  .metric { padding: 9px 12px; }
  .metric strong { margin-top: 4px; font-size: 21px; }
  .operations__primary { min-height: 180px; }
  .analysis-grid { flex-basis: 180px; }
  .activity-panel { flex-basis: 92px; }
  .activity-list article:nth-child(n+5) { display: none; }
}
@media (max-height: 840px) {
  .activity-panel { display: none; }
  .analysis-grid { flex-basis: 165px; }
  .metric p { display: none; }
  .ops-footnote { display: none; }
}
@media (max-height: 700px) {
  .analysis-grid { display: none; }
  .operations__primary { flex: 1 1 auto; }
}
@media (max-width: 1100px) {
  .operations__primary { grid-template-columns: minmax(0, 1fr) 245px; }
  .scene-layout { grid-template-columns: minmax(0, 1fr) 170px; }
}
@media (max-width: 900px) {
  .analysis-grid, .activity-panel { display: none; }
  .metric-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .operations__primary { min-height: 0; }
}
@media (max-width: 720px) {
  .operations { padding: 10px 12px; }
  .operations__actions .sync-state { display: none; }
  .metric p, h1 span { display: none; }
  .operations__primary { grid-template-columns: minmax(0, 1fr); }
  .risk-panel { display: none; }
  .scene-layout { grid-template-columns: minmax(0, 1fr) 150px; }
  .scene-filters > span, .ops-panel__heading .ops-pill { display: none; }
}
@media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto; } }
</style>
