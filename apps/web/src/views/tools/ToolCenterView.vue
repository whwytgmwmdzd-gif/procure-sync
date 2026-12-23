<template>
  <el-card class="management-card tool-center">
    <template #header>
      <div class="toolbar">
        <BusinessHeading
          code="TOOL"
          title="AI 工具与回执"
          description="查看模型可调用的工具、治理策略与写操作确认回执；结果未知的回执可人工核对处置。"
        />
        <div class="toolbar-actions">
          <el-button @click="goAudit">工具审计</el-button>
          <el-button @click="goObservability">运行观测</el-button>
          <el-button :loading="loading" @click="refreshAll">刷新</el-button>
        </div>
      </div>
    </template>

    <el-tabs v-model="activeTab" class="tool-tabs">
      <el-tab-pane label="工具目录" name="catalog">
        <el-table v-loading="loading" :data="catalog" stripe class="tool-table">
          <el-table-column prop="display" label="工具" min-width="150">
            <template #default="{ row }">
              <div class="tool-name">{{ row.display }}</div>
              <small class="tool-code">{{ row.name }}</small>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="90">
            <template #default="{ row }">
              <el-tag :type="row.read_only ? 'success' : 'warning'" effect="light">
                {{ row.read_only ? '只读' : '写入' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="required_permissions" label="所需权限" min-width="180">
            <template #default="{ row }">
              <span>{{ row.required_permissions.join('、') || '无' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="数据范围" min-width="110">
            <template #default="{ row }">{{ dataScopeLabel(row.data_scope) }}</template>
          </el-table-column>
          <el-table-column label="治理策略" min-width="200">
            <template #default="{ row }">
              <span>
                超时 {{ row.governance.timeout }}s ·
                {{ row.governance.idempotent ? '可重试' : '不重试' }}
                · 重试 {{ row.governance.max_retries }}
              </span>
              <br />
              <small>
                熔断 {{ row.governance.circuit_failure_threshold }} 次 /
                {{ row.governance.circuit_reset_seconds }}s
              </small>
            </template>
          </el-table-column>
          <el-table-column label="需确认" width="90">
            <template #default="{ row }">{{ row.confirm_required ? '是' : '否' }}</template>
          </el-table-column>
          <el-table-column label="启用" width="100">
            <template #default="{ row }">
              <el-switch
                :model-value="row.enabled"
                :loading="toggling === row.name"
                @change="(value: boolean) => toggleTool(row, value)"
              />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="90" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openTool(row)">详情</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="确认回执" name="receipts">
        <div class="receipt-filters">
          <el-select v-model="filters.status" clearable placeholder="回执状态" class="filter-select" @change="loadReceipts(1)">
            <el-option v-for="item in receiptStatuses" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-select v-model="filters.tool_name" clearable placeholder="写入工具" class="filter-select" @change="loadReceipts(1)">
            <el-option v-for="item in writeTools" :key="item.name" :label="item.display" :value="item.name" />
          </el-select>
          <el-input
            v-model="filters.user_id"
            clearable
            placeholder="确认人 ID"
            class="filter-input"
            @keyup.enter="loadReceipts(1)"
            @clear="loadReceipts(1)"
          />
          <el-date-picker
            v-model="dateRange"
            type="daterange"
            range-separator="至"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            value-format="YYYY-MM-DD"
            class="receipt-date"
            @change="loadReceipts(1)"
          />
          <el-button type="primary" @click="loadReceipts(1)">查询</el-button>
        </div>

        <el-table v-loading="receiptLoading" :data="receipts" stripe class="tool-table">
          <el-table-column prop="created_at" label="创建时间" min-width="170" :formatter="formatTime" />
          <el-table-column label="工具 / 动作" min-width="180">
            <template #default="{ row }">
              <div>{{ toolLabel(row.tool_name) }}</div>
              <small class="tool-code">{{ row.action || row.tool_name }}</small>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <el-tag :type="statusType(row.status)" effect="light">{{ statusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="确认人" min-width="150">
            <template #default="{ row }">
              <div>{{ row.confirmed_by_name || '—' }}</div>
              <small class="tool-code">{{ row.confirmed_by || '尚未确认' }}</small>
            </template>
          </el-table-column>
          <el-table-column prop="confirmed_role" label="确认角色" width="110" />
          <el-table-column prop="result_ref" label="业务单号" min-width="170">
            <template #default="{ row }">{{ row.result_ref || '—' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="90" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openReceipt(row)">详情</el-button>
            </template>
          </el-table-column>
        </el-table>

        <el-pagination
          class="tool-pagination"
          layout="total, prev, pager, next"
          :total="receiptTotal"
          :page-size="filters.page_size"
          :current-page="filters.page"
          @current-change="loadReceipts"
        />
      </el-tab-pane>
    </el-tabs>
  </el-card>

  <el-drawer v-model="toolDrawer" :title="selectedTool?.display || '工具详情'" size="520px">
    <div v-if="selectedTool" class="detail-body">
      <el-descriptions :column="1" border>
        <el-descriptions-item label="工具名">{{ selectedTool.name }}</el-descriptions-item>
        <el-descriptions-item label="类型">{{ selectedTool.read_only ? '只读' : '写入' }}</el-descriptions-item>
        <el-descriptions-item label="所需权限">{{ selectedTool.required_permissions.join('、') || '无' }}</el-descriptions-item>
        <el-descriptions-item label="数据范围">{{ dataScopeLabel(selectedTool.data_scope) }}</el-descriptions-item>
        <el-descriptions-item label="数据来源">{{ selectedTool.source_scope || '—' }}</el-descriptions-item>
        <el-descriptions-item label="需确认">{{ selectedTool.confirm_required ? '是' : '否' }}</el-descriptions-item>
        <el-descriptions-item label="启用状态">{{ selectedTool.enabled ? '启用' : '停用' }}</el-descriptions-item>
      </el-descriptions>
      <h4>用途说明</h4>
      <p class="detail-text">{{ selectedTool.description }}</p>
      <h4>参数 Schema</h4>
      <pre class="json-block">{{ JSON.stringify(selectedTool.params_schema, null, 2) }}</pre>
      <h4>治理策略</h4>
      <pre class="json-block">{{ JSON.stringify(selectedTool.governance, null, 2) }}</pre>
    </div>
  </el-drawer>

  <el-drawer v-model="receiptDrawer" title="确认回执详情" size="640px">
    <div v-if="selectedReceipt" class="detail-body">
      <el-descriptions :column="1" border>
        <el-descriptions-item label="回执 ID">{{ selectedReceipt.id }}</el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-tag :type="statusType(selectedReceipt.status)" effect="light">
            {{ statusLabel(selectedReceipt.status) }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="工具 / 动作">
          {{ toolLabel(selectedReceipt.tool_name) }} / {{ selectedReceipt.action || selectedReceipt.tool_name }}
        </el-descriptions-item>
        <el-descriptions-item label="确认人">
          {{ selectedReceipt.confirmed_by_name || '—' }}（{{ selectedReceipt.confirmed_by || '—' }}）
        </el-descriptions-item>
        <el-descriptions-item label="确认角色">{{ selectedReceipt.confirmed_role || '—' }}</el-descriptions-item>
        <el-descriptions-item label="确认时间">{{ formatTime(selectedReceipt.confirmed_at) }}</el-descriptions-item>
        <el-descriptions-item label="业务单号">{{ selectedReceipt.result_ref || '—' }}</el-descriptions-item>
        <el-descriptions-item label="来源接口">{{ selectedReceipt.source_scope || '—' }}</el-descriptions-item>
        <el-descriptions-item label="运行 / trace">{{ selectedReceipt.run_id || '—' }}</el-descriptions-item>
        <el-descriptions-item label="会话线程">{{ selectedReceipt.thread_id || '—' }}</el-descriptions-item>
        <el-descriptions-item label="幂等键">{{ selectedReceipt.idempotency_key || '—' }}</el-descriptions-item>
      </el-descriptions>

      <h4>参数摘要</h4>
      <pre class="json-block">{{ JSON.stringify(selectedReceipt.params, null, 2) }}</pre>
      <h4>确认预览</h4>
      <pre class="json-block">{{ JSON.stringify(selectedReceipt.preview, null, 2) }}</pre>
      <h4>执行结果</h4>
      <pre class="json-block">{{ JSON.stringify(selectedReceipt.result ?? selectedReceipt.error ?? {}, null, 2) }}</pre>

      <template v-if="selectedReceipt.resolution">
        <h4>人工处置</h4>
        <el-descriptions :column="1" border>
          <el-descriptions-item label="结论">{{ statusLabel(selectedReceipt.resolution) }}</el-descriptions-item>
          <el-descriptions-item label="处置人">{{ selectedReceipt.resolved_by_name || selectedReceipt.resolved_by }}</el-descriptions-item>
          <el-descriptions-item label="处置时间">{{ formatTime(selectedReceipt.resolved_at) }}</el-descriptions-item>
          <el-descriptions-item label="说明">{{ selectedReceipt.resolution_note || '—' }}</el-descriptions-item>
        </el-descriptions>
      </template>

      <div v-if="selectedReceipt.status === 'unknown'" class="resolve-actions">
        <el-input
          v-model="resolutionNote"
          type="textarea"
          :rows="2"
          maxlength="500"
          placeholder="填写核对依据，例如已在采购申请列表看到单据"
        />
        <div class="resolve-buttons">
          <el-button type="success" :loading="resolving" @click="resolveReceipt('succeeded')">
            核对为成功
          </el-button>
          <el-button type="danger" :loading="resolving" @click="resolveReceipt('failed')">
            标记为失败
          </el-button>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import BusinessHeading from '@/components/business-heading.vue'
import {
  getToolReceipt,
  listToolReceipts,
  listTools,
  resolveToolReceipt,
  updateTool,
  type ToolCatalogItem,
  type ToolReceipt,
  type ToolReceiptStatus
} from '@/api/tools'
import { useUserStore } from '@/stores/user'

/** 登录用户状态，提供管理员 Bearer 令牌。 */
const userStore = useUserStore()
/** 路由器实例，用于跳转到工具审计与运行观测页面。 */
const router = useRouter()
/** 当前页签。 */
const activeTab = ref<'catalog' | 'receipts'>('catalog')
/** 工具目录加载状态。 */
const loading = ref(false)
/** 回执列表加载状态。 */
const receiptLoading = ref(false)
/** 正在切换开关的工具名。 */
const toggling = ref('')
/** 工具目录数据。 */
const catalog = ref<ToolCatalogItem[]>([])
/** 回执列表数据。 */
const receipts = ref<ToolReceipt[]>([])
/** 回执总数。 */
const receiptTotal = ref(0)
/** 日期范围筛选值。 */
const dateRange = ref<[string, string] | null>(null)
/** 回执筛选条件。 */
const filters = reactive({
  /** 回执状态。 */
  status: '',
  /** 写入工具名。 */
  tool_name: '',
  /** 确认人 ID。 */
  user_id: '',
  /** 当前页码。 */
  page: 1,
  /** 每页数量。 */
  page_size: 20
})
/** 工具详情抽屉开关。 */
const toolDrawer = ref(false)
/** 当前查看的工具。 */
const selectedTool = ref<ToolCatalogItem | null>(null)
/** 回执详情抽屉开关。 */
const receiptDrawer = ref(false)
/** 当前查看的回执。 */
const selectedReceipt = ref<ToolReceipt | null>(null)
/** 人工处置说明。 */
const resolutionNote = ref('')
/** 人工处置请求中状态。 */
const resolving = ref(false)

/** 回执状态筛选项。 */
const receiptStatuses = [
  { value: 'pending_confirmation', label: '待确认' },
  { value: 'succeeded', label: '成功' },
  { value: 'failed', label: '失败' },
  { value: 'unknown', label: '结果未知' },
  { value: 'cancelled', label: '已取消' },
  { value: 'expired', label: '已失效' }
]

/** 写入工具筛选项。 */
const writeTools = computed(() => catalog.value.filter((item) => !item.read_only))

/** 状态中文名。 */
function statusLabel(status: string): string {
  return receiptStatuses.find((item) => item.value === status)?.label || status
}

/** 状态标签颜色。 */
function statusType(status: string): 'success' | 'warning' | 'danger' | 'info' | '' {
  if (status === 'succeeded') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'unknown') return 'warning'
  if (status === 'pending_confirmation') return ''
  return 'info'
}

/** 工具中文名，未知工具直接回显内部名。 */
function toolLabel(name: string): string {
  return catalog.value.find((item) => item.name === name)?.display || name
}

/** 工具数据范围中文名。 */
function dataScopeLabel(scope: string): string {
  if (scope === 'department') return '按部门隔离'
  if (scope === 'global') return '全局主数据'
  return scope || '—'
}

/** 格式化时间，空值显示占位符。 */
function formatTime(value: string): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

/** 加载工具目录。 */
async function loadCatalog(): Promise<void> {
  loading.value = true
  try {
    catalog.value = await listTools(userStore.token)
  } catch (error) {
    ElMessage.error((error as Error).message)
  } finally {
    loading.value = false
  }
}

/** 加载回执列表。 */
async function loadReceipts(page = filters.page): Promise<void> {
  filters.page = page
  receiptLoading.value = true
  try {
    const start = dateRange.value?.[0]
    const end = dateRange.value?.[1]
    const payload = await listToolReceipts(
      {
        status: filters.status,
        tool_name: filters.tool_name,
        user_id: filters.user_id.trim(),
        from: start ? `${start}T00:00:00+08:00` : undefined,
        to: end ? `${end}T23:59:59+08:00` : undefined,
        page: filters.page,
        page_size: filters.page_size
      },
      userStore.token
    )
    receipts.value = payload.items
    receiptTotal.value = payload.total
  } catch (error) {
    ElMessage.error((error as Error).message)
  } finally {
    receiptLoading.value = false
  }
}

/** 同时刷新目录与回执，避免页签切换看到旧数据。 */
async function refreshAll(): Promise<void> {
  await loadCatalog()
  await loadReceipts(1)
}

/** 打开工具参数与治理策略详情。 */
function openTool(tool: ToolCatalogItem): void {
  selectedTool.value = tool
  toolDrawer.value = true
}

/** 打开回执详情抽屉。 */
async function openReceipt(receipt: ToolReceipt): Promise<void> {
  selectedReceipt.value = receipt
  receiptDrawer.value = true
  resolutionNote.value = ''
  try {
    selectedReceipt.value = await getToolReceipt(receipt.id, userStore.token)
  } catch (error) {
    ElMessage.error((error as Error).message)
  }
}

/** 切换工具启用状态，失败时保持原值。 */
async function toggleTool(tool: ToolCatalogItem, enabled: boolean): Promise<void> {
  toggling.value = tool.name
  try {
    const updated = await updateTool(tool.name, enabled, userStore.token)
    const index = catalog.value.findIndex((item) => item.name === tool.name)
    if (index >= 0) catalog.value[index] = updated
    ElMessage.success(enabled ? '工具已启用' : '工具已停用')
  } catch (error) {
    ElMessage.error((error as Error).message)
  } finally {
    toggling.value = ''
  }
}

/** 对未知结果回执做人工处置，必须选择成功或失败并留下说明。 */
async function resolveReceipt(resolution: 'succeeded' | 'failed'): Promise<void> {
  if (!selectedReceipt.value) return
  const action = resolution === 'succeeded' ? '核对为成功' : '标记为失败'
  try {
    await ElMessageBox.confirm(
      `确认将回执 ${selectedReceipt.value.id} ${action}？处置后会记录你的账号与时间。`,
      '人工处置回执',
      { type: 'warning', confirmButtonText: '确认处置', cancelButtonText: '返回' }
    )
  } catch {
    return
  }
  resolving.value = true
  try {
    selectedReceipt.value = await resolveToolReceipt(
      selectedReceipt.value.id,
      resolution,
      resolutionNote.value.trim(),
      userStore.token
    )
    ElMessage.success('回执处置已记录')
    await loadReceipts()
  } catch (error) {
    ElMessage.error((error as Error).message)
  } finally {
    resolving.value = false
  }
}

onMounted(() => {
  void refreshAll()
})

/** 跳转到 AI 工具审计页。 */
function goAudit(): void {
  void router.push('/ai/audit')
}

/** 跳转到 AI 运行观测页。 */
function goObservability(): void {
  void router.push('/ai/observability')
}
</script>

<style scoped>
.tool-center { min-height: 100%; }
.tool-tabs { margin-top: 4px; }
.tool-table { width: 100%; }
.tool-name { font-weight: 600; }
.tool-code { color: var(--el-text-color-secondary); font-size: 12px; }
.receipt-filters { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }
.filter-select { width: 160px; }
.filter-input { width: 180px; }
.receipt-date { width: 260px; }
.tool-pagination { justify-content: flex-end; margin-top: 16px; }
.detail-body h4 { margin: 18px 0 8px; font-size: 14px; }
.detail-text { margin: 0; line-height: 1.7; color: var(--el-text-color-regular); }
.json-block {
  max-height: 320px;
  overflow: auto;
  margin: 0;
  padding: 12px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-primary);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
}
.resolve-actions { margin-top: 18px; display: grid; gap: 10px; }
.resolve-buttons { display: flex; gap: 10px; justify-content: flex-end; }
@media (max-width: 768px) {
  .filter-select, .filter-input, .receipt-date { width: 100%; }
}
</style>
