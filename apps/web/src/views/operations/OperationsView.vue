<template>
  <main ref="screen" class="operations">
    <header class="operations__header">
      <div class="operations__brand"><span class="operations__eyebrow">PROCURE SYNC / HOME</span><h1>采购协同中心<span>从采购到结算，业务全景可见</span></h1></div>
      <div class="operations__actions">
        <span v-if="userStore.canReview" class="sync-state" :class="{ 'sync-state--error': error }"><i />{{ loading ? '正在更新' : error ? '更新失败' : '30 秒自动更新' }}</span>
        <button v-if="userStore.canReview" type="button" :disabled="loading" @click="refresh">刷新</button>
        <button v-if="userStore.canReview" type="button" :disabled="exporting || !data" @click="exportReport">{{ exporting ? '导出中…' : '导出快照' }}</button>
        <button v-if="userStore.canReview" type="button" @click="toggleFullscreen">{{ fullscreen ? '退出全屏' : '全屏展示' }}</button>
        <router-link to="/admin" class="home-admin-entry">进入管理后台 <span aria-hidden="true">↗</span></router-link>
        <button type="button" :disabled="loggingOut" @click="logout">退出登录</button>
      </div>
    </header>
    <section v-if="!userStore.canReview" class="member-welcome">
      <span class="ops-kicker">YOUR WORKSPACE</span><h2>{{ userStore.user?.displayName }}，欢迎回来</h2>
      <p>从这里开始采购协作。进入管理后台，提交物料需求、跟进审批并查看业务进度。</p>
      <router-link to="/admin" class="home-admin-entry">进入管理后台 ↗</router-link>
      <router-link to="/purchase-requests" class="member-requests">查看采购申请 →</router-link>
    </section>
    <template v-else>
    <div v-if="error" class="operations__error" role="alert">{{ error }}<span v-if="data"> · 当前保留上次成功的数据</span><button type="button" @click="refresh">重试</button></div>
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
          <WarehouseScene :stock="visibleStock" :selected-id="selectedId" @select="selectedId = $event" />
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
        <router-link to="/admin" class="back-workbench">进入管理后台 <span>→</span></router-link>
      </section>
    </div>

    <section class="analysis-grid">
      <article class="ops-panel trend-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">CASH FLOW & PROCUREMENT</span><h2>采购与付款趋势</h2></div><select v-model.number="days" aria-label="趋势统计周期"><option :value="7">近 7 天</option><option :value="30">近 30 天</option><option :value="90">近 90 天</option></select></div><AnalyticsChart :option="trendOption" label="按北京时间自然日统计的订单和登记付款金额趋势" /><p class="ops-footnote">日期筛选仅影响此趋势；付款按登记时间统计，缺失日期补零。</p></article>
      <article class="ops-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">ORDER STATUS</span><h2>订单流转分布</h2></div><router-link to="/orders">查看订单 ↗</router-link></div><AnalyticsChart v-if="data?.orderStatuses.length" :option="statusOption" label="各状态订单数量分布" /><div v-else class="ops-empty chart-empty">{{ loading ? '加载中…' : '暂无订单' }}</div></article>
      <article class="ops-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">SUPPLIER RANKING</span><h2>供应商采购排行</h2></div><span class="ops-pill">TOP 5</span></div><ol v-if="data?.suppliers.length" class="supplier-ranking"><li v-for="(supplier, index) in data.suppliers" :key="supplier.id"><span>{{ String(index + 1).padStart(2, '0') }}</span><div><p>{{ supplier.name }}<strong>{{ money.format(supplier.amount) }}</strong></p><div class="ranking-track"><i :style="{ width: `${supplier.amount / Math.max(data.suppliers[0].amount, 1) * 100}%` }" /></div><small>{{ supplier.orders }} 笔订单</small></div></li></ol><div v-else class="ops-empty chart-empty">暂无供应商订单数据</div></article>
    </section>

    <section class="ops-panel activity-panel"><div class="ops-panel__heading"><div><span class="ops-kicker">APPROVAL ACTIVITY</span><h2>最近审批动态</h2></div><router-link to="/approvals">进入审批中心 ↗</router-link></div><div v-if="data?.activity.length" class="activity-list"><article v-for="item in data.activity" :key="item.id"><span :class="['activity-dot', { rejected: item.action === 'reject' }]" /><div><p>{{ item.title }}</p><small>{{ item.requestNo }} · {{ item.actor }}{{ item.action === 'approve' ? '审批通过' : '驳回申请' }}</small></div><time>{{ formatDate(item.createdAt) }}</time></article></div><p v-else class="ops-empty">暂无审批动态；申请提交并处理后将在此显示。</p></section>
    </template>
  </main>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isCancel } from 'axios'
import { ElMessage } from 'element-plus'
import type { OperationsDto } from '@procure-sync/shared'
import type { EChartsCoreOption } from 'echarts/core'
import request from '@/api/request'
import { authApi } from '@/api'
import { useUserStore } from '@/stores/user'
import { useRouter } from 'vue-router'

/** 首页不挂载后台布局，权限仍由服务端复核。 */
const userStore = useUserStore()
/** 首页与后台复用既有会话及路由。 */
const router = useRouter()
/** 防止退出按钮重复发送请求。 */
const loggingOut = ref(false)

/** 三维和图表各自异步分包，普通业务页面不下载可视化引擎。 */
const WarehouseScene = defineAsyncComponent(() => import('@/components/warehouse-scene.vue'))
/** 图表组件单独缓存，不随首页样式修改重新下载整个引擎。 */
const AnalyticsChart = defineAsyncComponent(() => import('@/components/analytics-chart.vue'))

/** 全屏根节点 */
const screen = ref<HTMLDivElement>()
/** 最新成功的服务端快照 */
const data = ref<OperationsDto>()
/** 趋势的北京时间自然日窗口 */
const days = ref(7)
/** 初次及手动加载状态 */
const loading = ref(false)
/** 导出期间避免重复下载 */
const exporting = ref(false)
/** 保留旧数据时明确提示刷新失败 */
const error = ref('')
/** 库存筛选条件 */
const keyword = ref('')
/** 预警筛选开关 */
const onlyLow = ref(false)
/** 列表与三维共享选择 */
const selectedId = ref('')
/** 跟随浏览器真实全屏状态 */
const fullscreen = ref(false)
/** 页面退出或更改日期时取消过时请求 */
let pending: AbortController | undefined
/** 轮询任务在离页时清除 */
let timer: ReturnType<typeof setInterval> | undefined
/** 元级金额显示保留到分 */
const money = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
/** 数量与后端四位小数保持一致 */
const quantity = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 })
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
  { label: '待审批申请', description: '全部申请，含本人提交', count: data.value?.metrics.pendingRequests ?? '—', path: '/approvals', symbol: '审', tone: 'mint' },
  { label: '待入库订单', description: '已确认，等待到货验收', count: data.value?.metrics.awaitingReceipt ?? '—', path: '/orders', symbol: '入', tone: 'blue' },
  { label: '逾期到货', description: '超过订单预计到货时间', count: data.value?.metrics.overdueOrders ?? '—', path: '/orders', symbol: '!', tone: 'amber' }
])
/** 图表按需显示两条金额序列，提示内容使用安全的画布文本。 */
const trendOption = computed<EChartsCoreOption>(() => ({
  color: ['#64e3bd', '#6b9ff7'], animationDuration: 300,
  tooltip: { trigger: 'axis', renderMode: 'richText', confine: true },
  legend: { top: 0, textStyle: { color: '#a6c2d2' }, itemWidth: 15, itemHeight: 3 },
  grid: { top: 40, right: 12, bottom: 24, left: 12, containLabel: true },
  xAxis: { type: 'category', data: data.value?.trend.map((row) => row.date.slice(5)) ?? [], boundaryGap: false, axisLine: { lineStyle: { color: '#294457' } }, axisLabel: { color: '#99b6c8' } },
  yAxis: { type: 'value', axisLabel: { color: '#99b6c8' }, splitLine: { lineStyle: { color: '#1d394b', type: 'dashed' } } },
  series: [
    { name: '订单金额', type: 'line', showSymbol: false, areaStyle: { opacity: 0.1 }, data: data.value?.trend.map((row) => row.orderAmount) ?? [] },
    { name: '登记付款', type: 'line', showSymbol: false, data: data.value?.trend.map((row) => row.paidAmount) ?? [] }
  ]
}))
/** 订单状态名称与数据库保持对应 */
const statusNames: Record<string, string> = { draft: '草稿', confirmed: '待入库', received: '已入库', invoiced: '已开票', paid: '已结清' }
/** 环形图同样读取服务端聚合结果 */
const statusOption = computed<EChartsCoreOption>(() => ({
  color: ['#64e3bd', '#6b9ff7', '#aa8ff7', '#efbb71', '#4fb1ca'],
  tooltip: { trigger: 'item', renderMode: 'richText', confine: true },
  legend: { bottom: 0, textStyle: { color: '#a6c2d2' }, itemWidth: 9, itemHeight: 9 },
  series: [{ type: 'pie', radius: ['48%', '70%'], center: ['50%', '43%'], label: { color: '#cee3ee', formatter: '{c} 单' }, data: (data.value?.orderStatuses ?? []).map((row) => ({ name: statusNames[row.status] ?? row.status, value: row.count })) }]
}))

/** 所有时间明确按北京时间显示，避免客户端时区影响解读。 */
function formatDate(value: string): string { return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) }

/** 新请求取代旧请求，失败保留上一快照并显示陈旧状态。 */
async function refresh(): Promise<void> {
  if (!userStore.canReview) return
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

/** 会话鉴权下载后立即回收临时对象地址。 */
async function exportReport(): Promise<void> {
  exporting.value = true
  try {
    const response = await request.get<Blob>('/dashboard/operations/export', { params: { days: days.value }, responseType: 'blob' })
    const address = URL.createObjectURL(response.data)
    const link = document.createElement('a'); link.href = address; link.download = `采购经营快照-${days.value}天.csv`; link.click()
    setTimeout(() => URL.revokeObjectURL(address), 1000)
  } catch { ElMessage.error('快照导出失败，请重试') } finally { exporting.value = false }
}

/** 浏览器不支持全屏时仍可继续使用完整首页。 */
async function toggleFullscreen(): Promise<void> {
  try { if (document.fullscreenElement) await document.exitFullscreen(); else await screen.value?.requestFullscreen() }
  catch { ElMessage.info('当前浏览器不支持全屏，可使用浏览器窗口最大化展示') }
}

/** ESC 退出全屏后按钮文案与浏览器同步。 */
function syncFullscreen(): void { fullscreen.value = document.fullscreenElement === screen.value }

/** 切回前台立即读取；后台页面暂停轮询。 */
function onVisibility(): void { if (!document.hidden) void refresh() }

/** 首页退出同样撤销服务端会话，成功后返回登录页。 */
async function logout(): Promise<void> {
  loggingOut.value = true
  try { await authApi.logout(); userStore.logout(); await router.replace('/login') }
  catch { ElMessage.error('退出失败，请重试') }
  finally { loggingOut.value = false }
}

watch(days, () => void refresh())
watch(visibleStock, (items) => { if (!items.some((item) => item.id === selectedId.value)) selectedId.value = items[0]?.id ?? '' })
onMounted(() => {
  void refresh()
  if (userStore.canReview) timer = setInterval(() => { if (!document.hidden && !loading.value) void refresh() }, 30000)
  document.addEventListener('visibilitychange', onVisibility)
  document.addEventListener('fullscreenchange', syncFullscreen)
})
onBeforeUnmount(() => {
  pending?.abort(); clearInterval(timer)
  document.removeEventListener('visibilitychange', onVisibility)
  document.removeEventListener('fullscreenchange', syncFullscreen)
})
</script>

<style scoped>
.operations { --ops-border: #254254; --ops-muted: #9bb8c9; color: #e2f0f7; background: #071a29; min-height: 100vh; min-height: 100dvh; padding: clamp(18px, 2.5vw, 44px); min-width: 0; }
.home-admin-entry { display: inline-flex; align-items: center; gap: 14px; border-radius: 7px; padding: 10px 16px; color: #0d3d3a; background: #9aebd5; font-size: 13px; font-weight: 650; white-space: nowrap; }
.member-welcome { max-width: 880px; margin: 12vh auto; padding: clamp(24px, 5vw, 64px); border: 1px solid var(--ops-border); border-radius: 18px; background: linear-gradient(125deg, #173b50, #0c2435); }
.member-welcome h2 { font-size: clamp(23px, 3vw, 36px); margin: 12px 0; }
.member-welcome p { color: var(--ops-muted); line-height: 1.9; margin-bottom: 30px; }
.member-requests { display: inline-block; color: #b1e4db; margin: 16px; font-size: 13px; }

.operations:fullscreen { overflow-y: auto; border-radius: 0; padding: 28px 40px; }
.operations__header { display: flex; justify-content: space-between; align-items: center; gap: 24px; flex-wrap: wrap; }
.operations__eyebrow, .ops-kicker { font: 500 10px/1.6 ui-monospace, monospace; color: #72d5be; letter-spacing: .14em; }
h1 { font-size: clamp(22px, 2.3vw, 32px); margin: 4px 0 0; letter-spacing: .03em; }
h1 span { display: block; margin-top: 8px; font-size: 12px; font-weight: 400; letter-spacing: .05em; color: var(--ops-muted); }
.operations__actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.operations button, .operations select, .operations input[type=search] { font: inherit; color: #d4e8f2; border: 1px solid #335065; border-radius: 7px; background: #122e41; padding: 8px 12px; }
.operations button, .operations select { cursor: pointer; font-size: 12px; }
.operations button:disabled { opacity: .5; cursor: wait; }
.operations button:focus-visible, .operations select:focus-visible, .operations input:focus-visible, .operations a:focus-visible { outline: 2px solid #75e4c5; outline-offset: 3px; }
.operations .button-accent { color: #0d3d3a; background: #9aebd5; border-color: #9aebd5; font-weight: 650; }
.sync-state { display: inline-flex; align-items: center; gap: 7px; color: #9eb9c6; font-size: 11px; margin-right: 7px; }
.sync-state i { width: 6px; height: 6px; border-radius: 50%; background: #64e3bd; box-shadow: 0 0 10px #64e3bd55; }
.sync-state--error i { background: #f5b25c; }
.operations__meta { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin: 22px 0 14px; font-size: 11px; color: var(--ops-muted); }
.operations__error { margin-top: 16px; background: #4e3824; border: 1px solid #97704c; border-radius: 8px; padding: 12px; font-size: 13px; }
.operations__error button { margin-left: 12px; }
.metric-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
.metric { position: relative; padding: 18px 20px; background: linear-gradient(120deg, #153348, #102638); border: 1px solid var(--ops-border); border-radius: 12px; overflow: hidden; }
.metric::after { content: ''; position: absolute; right: -16px; bottom: -35px; width: 110px; height: 110px; border: 1px solid #64e3bd13; border-radius: 50%; box-shadow: 0 0 0 16px #64e3bd05, 0 0 0 32px #64e3bd04; }
.metric__label { display: flex; justify-content: space-between; gap: 10px; color: #b7cfdd; font-size: 12px; }
.metric__label span { color: #60899f; font: 12px monospace; }
.metric strong { display: block; margin: 15px 0 9px; font-size: clamp(20px, 2vw, 30px); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.metric p { color: #8aa9bd; font-size: 11px; margin: 0; }
.metric--warning strong { color: #f1b76c; }
.operations__primary { display: grid; grid-template-columns: minmax(0, 2.6fr) minmax(270px, 1fr); gap: 16px; margin-top: 18px; }
.ops-panel { min-width: 0; background: #0c2435; border: 1px solid var(--ops-border); border-radius: 14px; padding: 18px; }
.ops-panel__heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; flex-wrap: wrap; }
.ops-panel__heading h2 { font-size: 17px; margin: 3px 0 0; font-weight: 600; }
.ops-panel__heading a { color: #8ddbc7; font-size: 11px; }
.ops-pill { font-size: 10px; color: #a5c5d6; border: 1px solid #29495d; padding: 4px 8px; border-radius: 5px; }
.scene-filters { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 14px; font-size: 11px; color: var(--ops-muted); }
.scene-filters label { display: flex; align-items: center; gap: 8px; }
.scene-filters input[type=search] { width: 180px; padding: 7px 10px; min-width: 0; font-size: 11px; }
.risk-switch { white-space: nowrap; cursor: pointer; }
.risk-switch input { accent-color: #75e4c5; }
.scene-layout { display: grid; grid-template-columns: minmax(0, 1fr) 205px; gap: 14px; }
.material-inspector { min-width: 0; height: 440px; display: flex; flex-direction: column; border-left: 1px solid #254254; padding-left: 14px; }
.material-detail { padding: 3px 0 12px; }
.material-detail h3 { font-size: 16px; margin: 7px 0; overflow-wrap: anywhere; }
.material-detail p { color: var(--ops-muted); font-size: 10px; overflow-wrap: anywhere; }
.material-detail strong { display: block; margin: 14px 0 8px; font-size: 28px; color: #82e0c5; }
.material-detail strong small { font-size: 12px; font-weight: 400; }
.material-detail > div { color: #82e0c5; font-size: 11px; }
.material-detail .warning { color: #efb96d; }
.material-list { overflow-y: auto; min-height: 0; }
.material-list button { display: flex; align-items: center; gap: 8px; border: 1px solid transparent; width: 100%; margin-bottom: 5px; padding: 10px 7px; text-align: left; background: transparent; }
.material-list button.active { border-color: #4d8f86; background: #16413f; }
.material-list button > i { flex: 0 0 6px; height: 6px; border-radius: 50%; background: #64e3bd; }
.material-list button > i.warning { background: #ffb454; }
.material-list button > span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.material-list small { display: block; font-size: 10px; color: var(--ops-muted); margin-top: 4px; font-weight: 400; }
.material-list b { font-size: 12px; text-align: right; }
.ops-footnote { font-size: 10px; color: #86a7bc; line-height: 1.8; margin: 12px 0 0; }
.risk-card { display: flex; gap: 12px; align-items: center; padding: 17px 0; border-bottom: 1px solid #1d3a4d; }
.risk-card__icon { display: grid; place-items: center; flex: 0 0 36px; height: 36px; border-radius: 10px; font-size: 14px; }
.mint { color: #90e6ce; background: #173d3b; }.blue { color: #99bffc; background: #1a3555; }.amber { color: #f2be7b; background: #443c30; }
.risk-card h3 { font-size: 13px; margin: 0 0 6px; }.risk-card p { font-size: 10px; color: var(--ops-muted); margin: 0; }.risk-card strong { margin-left: auto; font-size: 25px; }.risk-card > span:last-child { color: #6a91a8; font-size: 13px; }
.settlement { margin: 24px 0; }.settlement > span { color: var(--ops-muted); font-size: 12px; }.settlement strong { display: block; margin: 12px 0; font-size: 33px; color: #90e6ce; }.settlement small { font-size: 16px; }.settlement p { color: #86a7bc; line-height: 1.7; font-size: 10px; }
.settlement__track, .ranking-track { height: 5px; background: #1b394c; border-radius: 8px; overflow: hidden; }.settlement__track span, .ranking-track i { height: 100%; display: block; background: linear-gradient(90deg, #308d84, #8ae3c6); border-radius: 8px; }
.back-workbench { display: flex; justify-content: space-between; padding: 12px; border: 1px solid #355265; border-radius: 7px; color: #bee3dd; font-size: 12px; }
.analysis-grid { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) minmax(0, 1fr); gap: 16px; margin-top: 16px; }
.supplier-ranking { padding: 0; margin: 0; list-style: none; }.supplier-ranking li { display: flex; gap: 12px; margin: 18px 0; }.supplier-ranking li > span { color: #6ca692; font: 16px/1.8 monospace; }.supplier-ranking li > div { flex: 1; min-width: 0; }.supplier-ranking p { display: flex; justify-content: space-between; gap: 8px; font-size: 11px; margin: 0 0 8px; overflow-wrap: anywhere; }.supplier-ranking strong { white-space: nowrap; font-size: 11px; font-weight: 500; color: #92dfcb; }.supplier-ranking small { font-size: 10px; color: var(--ops-muted); display: block; margin-top: 6px; }
.ops-empty { color: #8caec2; font-size: 12px; padding: 24px 0; line-height: 1.8; }.chart-empty { display: grid; place-items: center; height: 240px; }
.activity-panel { margin-top: 16px; }.activity-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 28px; }.activity-list article { display: flex; gap: 10px; align-items: center; border-bottom: 1px solid #1c3749; padding: 12px 0; }.activity-list article > div { min-width: 0; }.activity-list p { margin: 0 0 6px; font-size: 12px; overflow-wrap: anywhere; }.activity-list small, .activity-list time { color: var(--ops-muted); font-size: 10px; }.activity-list time { margin-left: auto; text-align: right; flex: 0 0 104px; line-height: 1.6; }.activity-dot { width: 6px; height: 6px; flex: 0 0 6px; border-radius: 50%; background: #64e3bd; }.activity-dot.rejected { background: #f5b25c; }
@media (max-width: 1350px) { .operations__primary { grid-template-columns: minmax(0, 1fr); }.risk-panel { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0 22px; }.risk-panel .ops-panel__heading { grid-column: 1 / -1; }.risk-panel .settlement { grid-column: span 2; margin: 15px 0 0; }.risk-panel .back-workbench { align-self: end; }.analysis-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }.trend-panel { grid-column: 1 / -1; } }
@media (max-width: 900px) { .metric-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }.scene-layout { grid-template-columns: minmax(0, 1fr) 180px; } }
@media (max-width: 760px) { .operations { padding: 14px; border-radius: 12px; }.operations:fullscreen { padding: 14px; }.operations__actions { gap: 6px; }.sync-state { width: 100%; margin: 0 0 4px; }.metric-grid { gap: 8px; }.metric { padding: 13px; }.metric strong { font-size: 20px; }.metric__label span { display: none; }.ops-panel { padding: 13px; }.scene-layout { grid-template-columns: minmax(0, 1fr); }.material-inspector { border-left: 0; padding: 0; height: auto; }.material-list { max-height: 180px; }.material-detail strong { font-size: 24px; }.risk-panel { display: block; }.settlement { margin-bottom: 16px !important; }.analysis-grid { grid-template-columns: minmax(0, 1fr); }.trend-panel { grid-column: auto; }.activity-list { grid-template-columns: minmax(0, 1fr); }.scene-filters input[type=search] { width: 160px; } }
@media (max-width: 760px) { .operations { border-radius: 0; } }
@media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto; } }
</style>
