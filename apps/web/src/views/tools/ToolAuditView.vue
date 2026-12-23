<template>
  <el-card class="management-card tool-audit">
    <template #header>
      <div class="toolbar">
        <BusinessHeading
          code="AUDIT"
          title="AI 工具审计"
          description="按操作人、部门、工具与结果检索全量工具调用记录，核对越权拒绝、确认门禁与运行关联；普通账号无权查看。"
        />
        <div class="toolbar-actions">
          <el-button @click="goTools">工具清单</el-button>
          <el-button @click="goObservability">运行观测</el-button>
          <el-button :loading="loading" @click="refreshAll">刷新</el-button>
        </div>
      </div>
    </template>

    <div class="audit-filters">
      <el-date-picker
        v-model="dateRange"
        type="daterange"
        range-separator="至"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
        value-format="YYYY-MM-DD"
        class="audit-date"
        @change="loadAudits(1)"
      />
      <el-select
        v-model="filters.user_id"
        clearable
        filterable
        placeholder="操作人"
        class="filter-select"
        @change="loadAudits(1)"
      >
        <el-option
          v-for="user in options.users"
          :key="user.id"
          :label="user.name ? `${user.name}（${user.id}）` : user.id"
          :value="user.id"
        />
      </el-select>
      <el-select
        v-model="filters.department"
        clearable
        filterable
        placeholder="所属部门"
        class="filter-select"
        @change="loadAudits(1)"
      >
        <el-option v-for="department in options.departments" :key="department" :label="department" :value="department" />
      </el-select>
      <el-select
        v-model="filters.tool_name"
        clearable
        filterable
        placeholder="工具"
        class="filter-select"
        @change="loadAudits(1)"
      >
        <el-option
          v-for="tool in options.tools"
          :key="tool.name"
          :label="tool.display || tool.name"
          :value="tool.name"
        />
      </el-select>
      <el-select
        v-model="filters.result_status"
        clearable
        placeholder="结果状态"
        class="filter-select"
        @change="loadAudits(1)"
      >
        <el-option
          v-for="status in statusChoices"
          :key="status"
          :label="statusLabel(status)"
          :value="status"
        />
      </el-select>
      <el-select
        v-model="filters.allowed"
        clearable
        placeholder="允许/拒绝"
        class="filter-select"
        @change="loadAudits(1)"
      >
        <el-option label="允许" value="allowed" />
        <el-option label="拒绝" value="denied" />
      </el-select>
      <el-select
        v-model="filters.read_write"
        clearable
        placeholder="读写类型"
        class="filter-select"
        @change="loadAudits(1)"
      >
        <el-option label="只读" value="read" />
        <el-option label="写入" value="write" />
      </el-select>
      <el-button type="primary" @click="loadAudits(1)">查询</el-button>
      <el-button @click="resetFilters">重置</el-button>
    </div>

    <el-table v-loading="loading" :data="audits" stripe class="audit-table">
      <el-table-column label="时间" min-width="168">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作人" min-width="160">
        <template #default="{ row }">
          <div class="audit-primary">{{ row.user_name || row.user_id || '匿名' }}</div>
          <small class="audit-secondary">
            {{ row.user_id || '无账号' }}{{ row.role ? ` · ${row.role}` : '' }}
          </small>
        </template>
      </el-table-column>
      <el-table-column label="部门" min-width="110">
        <template #default="{ row }">{{ row.department || '—' }}</template>
      </el-table-column>
      <el-table-column label="工具 / 动作" min-width="180">
        <template #default="{ row }">
          <div class="audit-primary">{{ toolLabel(row) }}</div>
          <small class="audit-secondary">{{ row.action || row.tool_name }}</small>
        </template>
      </el-table-column>
      <el-table-column label="读写" width="80">
        <template #default="{ row }">
          <el-tag :type="row.read_write === 'write' ? 'warning' : 'success'" effect="light">
            {{ row.read_write === 'write' ? '写入' : '只读' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="决策" width="110">
        <template #default="{ row }">
          <el-tag :type="row.allowed ? 'success' : 'danger'" effect="light">
            {{ row.allowed ? '允许' : '拒绝' }}
          </el-tag>
          <small v-if="!row.allowed && row.deny_reason" class="audit-secondary audit-deny">
            {{ denyReasonLabel(row.deny_reason) }}
          </small>
        </template>
      </el-table-column>
      <el-table-column label="结果" width="130">
        <template #default="{ row }">
          <el-tag :type="statusType(row.result_status)" effect="light">
            {{ statusLabel(row.result_status) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="确认" width="128">
        <template #default="{ row }">
          <template v-if="row.confirmation_required">
            <span>{{ confirmationStatusLabel(row.confirmation_status) }}</span>
            <small v-if="row.confirmed_by_name || row.confirmed_by" class="audit-secondary">
              {{ row.confirmed_by_name || row.confirmed_by }}
            </small>
          </template>
          <span v-else class="audit-secondary">无需确认</span>
        </template>
      </el-table-column>
      <el-table-column label="运行 ID" min-width="150">
        <template #default="{ row }">
          <span v-if="row.run_id" class="audit-run-id" :title="row.run_id">{{ row.run_id }}</span>
          <span v-else class="audit-secondary">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="84" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openAudit(row)">详情</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-pagination
      class="audit-pagination"
      background
      layout="total, sizes, prev, pager, next"
      :total="total"
      :current-page="filters.page"
      :page-size="filters.page_size"
      :page-sizes="[10, 20, 50]"
      @current-change="loadAudits"
      @size-change="handleSizeChange"
    />
  </el-card>

  <el-drawer v-model="detailDrawer" title="审计详情" size="min(720px, 100%)" destroy-on-close>
    <div v-loading="detailLoading" class="detail-body">
      <template v-if="selectedAudit">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="审计 ID">{{ selectedAudit.id }}</el-descriptions-item>
          <el-descriptions-item label="时间">{{ formatTime(selectedAudit.created_at) }}</el-descriptions-item>
          <el-descriptions-item label="操作人">
            {{ selectedAudit.user_name || '—' }}（{{ selectedAudit.user_id || '匿名' }}）
          </el-descriptions-item>
          <el-descriptions-item label="角色 / 部门">
            {{ selectedAudit.role || '—' }} / {{ selectedAudit.department || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="工具 / 动作">
            {{ toolLabel(selectedAudit) }} / {{ selectedAudit.action || selectedAudit.tool_name }}
          </el-descriptions-item>
          <el-descriptions-item label="读写类型">
            {{ selectedAudit.read_write === 'write' ? '写入' : '只读' }}
          </el-descriptions-item>
          <el-descriptions-item label="允许 / 拒绝">
            <el-tag :type="selectedAudit.allowed ? 'success' : 'danger'" effect="light">
              {{ selectedAudit.allowed ? '允许' : '拒绝' }}
            </el-tag>
            <span v-if="selectedAudit.deny_reason" class="detail-extra">
              {{ denyReasonLabel(selectedAudit.deny_reason) }}（{{ selectedAudit.deny_reason }}）
            </span>
          </el-descriptions-item>
          <el-descriptions-item label="结果状态">
            <el-tag :type="statusType(selectedAudit.result_status)" effect="light">
              {{ statusLabel(selectedAudit.result_status) }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="错误信息">
            {{ selectedAudit.error_message || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="确认要求 / 状态">
            {{ selectedAudit.confirmation_required ? '需要人工确认' : '无需确认' }}
            · {{ selectedAudit.confirmation_status ? confirmationStatusLabel(selectedAudit.confirmation_status) : '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="确认人">
            {{ selectedAudit.confirmed_by_name || '—' }}
            {{ selectedAudit.confirmed_by ? `（${selectedAudit.confirmed_by}）` : '' }}
          </el-descriptions-item>
          <el-descriptions-item label="确认角色 / 部门">
            {{ selectedAudit.confirmed_role || '—' }} / {{ selectedAudit.confirmed_department || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="确认时间">
            {{ formatTime(selectedAudit.confirmed_at) }}
          </el-descriptions-item>
          <el-descriptions-item label="运行 ID">{{ selectedAudit.run_id || '—' }}</el-descriptions-item>
          <el-descriptions-item label="Trace ID">{{ selectedAudit.trace_id || '—' }}</el-descriptions-item>
          <el-descriptions-item label="会话线程">{{ selectedAudit.thread_id || '—' }}</el-descriptions-item>
          <el-descriptions-item label="回执 ID">{{ selectedAudit.receipt_id || '—' }}</el-descriptions-item>
          <el-descriptions-item label="来源接口">{{ selectedAudit.source_scope || '—' }}</el-descriptions-item>
          <el-descriptions-item label="耗时">{{ selectedAudit.duration_ms }} ms</el-descriptions-item>
        </el-descriptions>

        <h4>参数摘要</h4>
        <pre class="json-block">{{ JSON.stringify(selectedAudit.arguments, null, 2) }}</pre>
        <h4>结果摘要</h4>
        <pre class="json-block">{{ JSON.stringify(selectedAudit.result, null, 2) }}</pre>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import BusinessHeading from '@/components/business-heading.vue'
import {
  getToolAudit,
  getToolAuditOptions,
  listToolAudits,
  type ToolAuditItem,
  type ToolAuditOptions
} from '@/api/audit'
import { useUserStore } from '@/stores/user'

/** 路由器实例，用于与工具清单和运行观测页面互跳。 */
const router = useRouter()
/** 当前登录用户状态，提供管理员 Bearer 令牌。 */
const userStore = useUserStore()
/** 审计列表加载状态。 */
const loading = ref(false)
/** 审计详情加载状态。 */
const detailLoading = ref(false)
/** 审计列表数据。 */
const audits = ref<ToolAuditItem[]>([])
/** 当前筛选条件下的总条数。 */
const total = ref(0)
/** 日期范围筛选值。 */
const dateRange = ref<[string, string] | null>(null)
/** 筛选项候选值。 */
const options = reactive<ToolAuditOptions>({
  /** 已出现过的部门列表。 */
  departments: [],
  /** 已出现过的结果状态列表。 */
  statuses: [],
  /** 已出现过的操作人选项。 */
  users: [],
  /** 当前注册表里的全部工具。 */
  tools: []
})
/** 审计列表查询条件与分页状态。 */
const filters = reactive({
  /** 操作人账号 ID。 */
  user_id: '',
  /** 操作人所属部门。 */
  department: '',
  /** 工具函数名。 */
  tool_name: '',
  /** 结果状态。 */
  result_status: '',
  /** 允许或拒绝筛选。 */
  allowed: '' as '' | 'allowed' | 'denied',
  /** 读写类型筛选。 */
  read_write: '' as '' | 'read' | 'write',
  /** 当前页码。 */
  page: 1,
  /** 每页条数。 */
  page_size: 20
})
/** 审计详情抽屉是否打开。 */
const detailDrawer = ref(false)
/** 当前查看的审计记录。 */
const selectedAudit = ref<ToolAuditItem | null>(null)

/** 常见结果状态，作为动态候选项为空时的稳定补齐。 */
const knownStatuses = [
  'succeeded',
  'failed',
  'denied',
  'forbidden',
  'timeout',
  'pending_confirmation',
  'confirmation_required',
  'unknown',
  'cancelled',
  'expired',
  'disabled',
  'unauthorized'
]

/** 合并动态状态与常见状态，保证无历史数据时仍可筛选。 */
const statusChoices = computed(() => {
  return Array.from(new Set([...knownStatuses, ...options.statuses]))
})

/** 结果状态中文名，未知状态直接回显编码。 */
function statusLabel(status: string): string {
  /** 状态编码到中文标签的映射。 */
  const labels: Record<string, string> = {
    succeeded: '成功',
    success: '成功',
    ok: '成功',
    failed: '失败',
    error: '失败',
    denied: '权限拒绝',
    forbidden: '越权拒绝',
    timeout: '超时',
    pending_confirmation: '待确认',
    confirmation_required: '待确认',
    unknown: '结果未知',
    cancelled: '已取消',
    expired: '已失效',
    disabled: '工具停用',
    unauthorized: '未认证',
    invalid_arguments: '参数错误',
    circuit_open: '熔断',
    skipped: '已跳过'
  }
  return labels[status] || status || '—'
}

/** 结果状态标签颜色。 */
function statusType(status: string): 'success' | 'warning' | 'danger' | 'info' | '' {
  if (['succeeded', 'success', 'ok'].includes(status)) return 'success'
  if (['failed', 'error', 'denied', 'forbidden', 'unauthorized', 'invalid_arguments'].includes(status)) {
    return 'danger'
  }
  if (['pending_confirmation', 'confirmation_required', 'timeout', 'unknown', 'circuit_open'].includes(status)) {
    return 'warning'
  }
  return 'info'
}

/** 确认状态中文名。 */
function confirmationStatusLabel(status: string): string {
  /** 确认状态编码到中文标签的映射。 */
  const labels: Record<string, string> = {
    pending: '待确认',
    not_required: '无需确认',
    confirmed: '已确认',
    declined: '已拒绝',
    cancelled: '已取消',
    expired: '已失效',
    failed: '确认失败'
  }
  return labels[status] || status || '—'
}

/** 拒绝原因中文名，未知编码直接回显。 */
function denyReasonLabel(reason: string): string {
  /** 拒绝原因编码到中文标签的映射。 */
  const labels: Record<string, string> = {
    permission_denied: '缺少工具权限',
    forbidden: '越权访问',
    tool_disabled: '工具已停用',
    circuit_open: '工具熔断中',
    confirmation_forbidden: '确认账号不匹配',
    confirmation_expired: '确认凭证失效',
    cancelled_by_user: '用户取消',
    rejected_by_user: '用户拒绝',
    not_confirmed: '未确认'
  }
  return labels[reason] || reason || '无'
}

/** 工具展示名，未命中注册表时回显内部名。 */
function toolLabel(item: Pick<ToolAuditItem, 'tool_name' | 'display'>): string {
  return item.display || options.tools.find((tool) => tool.name === item.tool_name)?.display || item.tool_name || '未知工具'
}

/** 格式化 ISO 时间为本地可读文本。 */
function formatTime(value: string): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

/** 加载筛选项候选值，失败不阻塞列表展示。 */
async function loadOptions(): Promise<void> {
  try {
    const payload = await getToolAuditOptions(userStore.token)
    options.departments = payload.departments || []
    options.statuses = payload.statuses || []
    options.users = payload.users || []
    options.tools = payload.tools || []
  } catch (error) {
    ElMessage.error((error as Error).message)
  }
}

/** 按当前筛选条件分页加载审计列表。 */
async function loadAudits(page = filters.page): Promise<void> {
  filters.page = page
  loading.value = true
  try {
    const start = dateRange.value?.[0]
    const end = dateRange.value?.[1]
    const payload = await listToolAudits(
      {
        user_id: filters.user_id,
        department: filters.department,
        tool_name: filters.tool_name,
        result_status: filters.result_status,
        allowed: filters.allowed,
        read_write: filters.read_write,
        from: start ? `${start}T00:00:00+08:00` : undefined,
        to: end ? `${end}T23:59:59+08:00` : undefined,
        page: filters.page,
        page_size: filters.page_size
      },
      userStore.token
    )
    audits.value = payload.items
    total.value = payload.total
  } catch (error) {
    ElMessage.error((error as Error).message)
  } finally {
    loading.value = false
  }
}

/** 同时刷新筛选项与列表。 */
async function refreshAll(): Promise<void> {
  await loadOptions()
  await loadAudits(1)
}

/** 清空全部筛选条件并回到第一页。 */
function resetFilters(): void {
  dateRange.value = null
  filters.user_id = ''
  filters.department = ''
  filters.tool_name = ''
  filters.result_status = ''
  filters.allowed = ''
  filters.read_write = ''
  void loadAudits(1)
}

/** 修改每页条数后回到第一页。 */
function handleSizeChange(size: number): void {
  filters.page_size = size
  void loadAudits(1)
}

/** 打开审计详情并拉取完整记录，避免列表摘要缺少字段。 */
async function openAudit(item: ToolAuditItem): Promise<void> {
  selectedAudit.value = item
  detailDrawer.value = true
  detailLoading.value = true
  try {
    selectedAudit.value = await getToolAudit(item.id, userStore.token)
  } catch (error) {
    ElMessage.error((error as Error).message)
  } finally {
    detailLoading.value = false
  }
}

/** 跳转到工具清单与回执页。 */
function goTools(): void {
  void router.push('/ai/tools')
}

/** 跳转到 AI 运行观测页。 */
function goObservability(): void {
  void router.push('/ai/observability')
}

onMounted(() => {
  void refreshAll()
})
</script>

<style scoped>
.tool-audit { min-height: 100%; }
.audit-filters { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }
.filter-select { width: 160px; }
.audit-date { width: 250px; }
.audit-table { width: 100%; }
.audit-primary { color: var(--ps-ink); font-weight: 600; }
.audit-secondary { color: var(--ps-muted); font-size: 12px; }
.audit-deny { display: block; margin-top: 4px; }
.audit-run-id {
  display: inline-block;
  max-width: 150px;
  overflow: hidden;
  color: var(--ps-muted);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}
.audit-pagination { justify-content: flex-end; margin-top: 16px; }
.detail-body { min-height: 180px; }
.detail-extra { margin-left: 8px; color: var(--ps-muted); font-size: 12px; }
.detail-body h4 { margin: 18px 0 8px; font-size: 14px; }
.json-block {
  max-height: 320px;
  overflow: auto;
  margin: 0;
  padding: 12px;
  border-radius: 8px;
  background: var(--ps-surface-soft);
  color: var(--ps-text);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
}
@media (max-width: 768px) {
  .filter-select, .audit-date { width: 100%; }
  .audit-pagination { justify-content: flex-start; }
}
</style>
