<template>
  <el-card class="management-card handoff-page">
    <template #header>
      <div class="toolbar">
        <BusinessHeading
          code="HO"
          title="转人工处理"
          description="查看等待人工的 AI 会话，核对摘要与检查点后提交回复；回复会恢复暂停的图并写入用户会话历史。"
        />
        <div class="toolbar-actions">
          <el-select v-model="filters.status" class="filter-select" aria-label="状态筛选" @change="loadQueue">
            <el-option label="全部状态" value="" />
            <el-option label="等待人工" value="waiting_human" />
            <el-option label="已处理" value="closed" />
          </el-select>
          <el-input
            v-if="scope.cross_department"
            v-model="filters.department"
            clearable
            class="filter-input"
            placeholder="部门筛选"
            @keyup.enter="loadQueue"
            @clear="loadQueue"
          />
          <el-button :loading="loading" @click="loadQueue">刷新</el-button>
        </div>
      </div>
    </template>

    <el-alert
      v-if="!scope.cross_department"
      class="handoff-scope"
      type="info"
      :closable="false"
      show-icon
      :title="`当前仅显示 ${scope.department || '本部门'} 的转人工记录`"
    />

    <el-table
      v-loading="loading"
      :data="items"
      stripe
      class="handoff-table"
      empty-text="暂无转人工记录"
    >
      <el-table-column label="创建时间" min-width="150">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="发起人" min-width="150">
        <template #default="{ row }">
          <div>{{ row.user_name || row.user_id }}</div>
          <small class="handoff-muted">{{ row.department || '未分配部门' }}</small>
        </template>
      </el-table-column>
      <el-table-column label="原因" min-width="120">
        <template #default="{ row }">{{ row.reason_label || row.reason }}</template>
      </el-table-column>
      <el-table-column prop="summary" label="摘要" min-width="240" show-overflow-tooltip />
      <el-table-column label="状态" width="110">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" effect="light">
            {{ row.status_label || statusLabel(row.status) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="处理人" width="120">
        <template #default="{ row }">{{ row.assigned_name || '—' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="100" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">
            {{ row.status === 'waiting_human' ? '处理' : '详情' }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog
      v-model="detail.visible"
      title="转人工详情"
      width="min(640px, 94vw)"
      append-to-body
      destroy-on-close
    >
      <p v-if="detail.loading" class="handoff-loading">正在加载详情…</p>
      <template v-else-if="detail.item">
        <dl class="handoff-detail">
          <div>
            <dt>发起人</dt>
            <dd>{{ detail.item.user_name || detail.item.user_id }}（{{ detail.item.department || '未分配部门' }}）</dd>
          </div>
          <div>
            <dt>原因</dt>
            <dd>{{ detail.item.reason_label || detail.item.reason }}</dd>
          </div>
          <div>
            <dt>状态</dt>
            <dd>{{ detail.item.status_label || statusLabel(detail.item.status) }}</dd>
          </div>
          <div>
            <dt>创建时间</dt>
            <dd>{{ formatTime(detail.item.created_at) }}</dd>
          </div>
          <div>
            <dt>会话线程</dt>
            <dd class="handoff-mono">{{ detail.item.thread_id || '—' }}</dd>
          </div>
          <div>
            <dt>检查点</dt>
            <dd>{{ checkpointText }}</dd>
          </div>
        </dl>
        <p class="handoff-summary-title">会话摘要</p>
        <p class="handoff-summary">{{ detail.item.summary || '无摘要' }}</p>
        <p v-if="detail.error" class="handoff-error" role="alert">{{ detail.error }}</p>
        <template v-if="detail.item.status === 'waiting_human'">
          <el-input
            v-model="detail.reply"
            type="textarea"
            :rows="4"
            maxlength="3000"
            show-word-limit
            placeholder="填写给用户的最终回复，提交后会恢复暂停的会话并写入会话历史"
          />
          <p v-if="!detail.checkpoint?.exists" class="handoff-warning">
            检查点已不存在，无法恢复该会话；可等待用户重新发起或直接联系用户。
          </p>
        </template>
        <p v-else class="handoff-reply">{{ detail.item.reply || '暂无人工回复' }}</p>
      </template>
      <template #footer>
        <el-button @click="detail.visible = false">关闭</el-button>
        <el-button
          v-if="canReply"
          type="primary"
          :loading="detail.saving"
          :disabled="!detail.reply.trim()"
          @click="submitReply"
        >
          提交回复
        </el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'

import BusinessHeading from '@/components/business-heading.vue'
import {
  getAiHandoff,
  listAiHandoffQueue,
  replyAiHandoff,
  type AiHandoff,
  type AiHandoffCheckpoint
} from '@/api/ai'
import { useUserStore } from '@/stores/user'

/** 登录状态提供客服 Bearer 令牌，部门范围由后端再次校验。 */
const userStore = useUserStore()
/** 队列加载状态。 */
const loading = ref(false)
/** 当前筛选条件下的转人工记录。 */
const items = ref<AiHandoff[]>([])
/** 后端返回的数据范围，非管理员只能看到本部门。 */
const scope = ref<{ department: string; cross_department: boolean }>({
  department: '',
  cross_department: true
})
/** 列表筛选条件。 */
const filters = reactive({
  /** 状态筛选，空串表示全部。 */
  status: 'waiting_human',
  /** 部门筛选，仅跨部门角色可用。 */
  department: ''
})
/** 详情弹窗状态与人工回复草稿。 */
const detail = reactive<{
  /** 弹窗是否显示。 */
  visible: boolean
  /** 详情加载状态。 */
  loading: boolean
  /** 回复提交状态。 */
  saving: boolean
  /** 可读错误。 */
  error: string
  /** 人工回复草稿。 */
  reply: string
  /** 当前记录。 */
  item: AiHandoff | null
  /** 检查点信息。 */
  checkpoint: AiHandoffCheckpoint | null
}>({
  visible: false,
  loading: false,
  saving: false,
  error: '',
  reply: '',
  item: null,
  checkpoint: null
})
/** 只有等待人工且检查点存在时才允许提交回复。 */
const canReply = computed(
  () => detail.item?.status === 'waiting_human' && Boolean(detail.checkpoint?.exists)
)
/** 把检查点状态翻译成一行可读说明。 */
const checkpointText = computed(() => {
  if (!detail.checkpoint?.exists) return '不存在或已结束'
  const next = detail.checkpoint.next.join('、') || '无'
  return `存在，下一个节点：${next}`
})

/** 拉取队列；失败只提示，不阻塞页面其他操作。 */
async function loadQueue(): Promise<void> {
  if (!userStore.token) return
  loading.value = true
  try {
    const result = await listAiHandoffQueue(
      { status: filters.status, department: filters.department },
      userStore.token
    )
    items.value = result.items
    scope.value = result.scope
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '加载转人工队列失败')
  } finally {
    loading.value = false
  }
}

/** 打开详情并在回复前核对检查点是否仍可恢复。 */
async function openDetail(row: AiHandoff): Promise<void> {
  detail.visible = true
  detail.loading = true
  detail.saving = false
  detail.error = ''
  detail.reply = ''
  detail.item = row
  detail.checkpoint = null
  try {
    const result = await getAiHandoff(row.id, userStore.token)
    detail.item = result.item
    detail.checkpoint = result.checkpoint
  } catch (cause) {
    detail.error = cause instanceof Error ? cause.message : '加载转人工详情失败'
  } finally {
    detail.loading = false
  }
}

/** 提交人工回复并刷新列表中的对应记录。 */
async function submitReply(): Promise<void> {
  const item = detail.item
  const reply = detail.reply.trim()
  if (!item || !reply || detail.saving) return
  detail.saving = true
  detail.error = ''
  try {
    const result = await replyAiHandoff(item.id, reply, userStore.token)
    detail.item = result.item
    detail.checkpoint = null
    items.value = items.value.map((row) => (row.id === result.item.id ? result.item : row))
    detail.visible = false
    ElMessage.success('人工回复已提交，会话已恢复')
  } catch (cause) {
    detail.error = cause instanceof Error ? cause.message : '提交人工回复失败'
  } finally {
    detail.saving = false
  }
}

/** 转人工状态中文名，与后端标签保持一致。 */
function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    waiting_human: '等待人工',
    resumed: '正在恢复',
    closed: '已处理'
  }
  return labels[status] || status
}

/** 状态标签颜色：等待中提示、已完成成功。 */
function statusType(status: string): 'warning' | 'success' | 'info' {
  if (status === 'waiting_human') return 'warning'
  if (status === 'closed') return 'success'
  return 'info'
}

/** 时间统一展示为本地日期与时间。 */
function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  }).format(date)
}

onMounted(() => {
  void loadQueue()
})
</script>

<style scoped>
.handoff-scope {
  margin-bottom: 12px;
}

.handoff-table {
  width: 100%;
}

.handoff-muted {
  color: var(--ps-muted);
  font-size: 11px;
}

.handoff-loading {
  margin: 0;
  color: var(--ps-muted);
  font-size: 13px;
}

.handoff-detail {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 18px;
  margin: 0 0 14px;
}

.handoff-detail div {
  min-width: 0;
}

.handoff-detail dt {
  color: var(--ps-muted);
  font-size: 12px;
}

.handoff-detail dd {
  margin: 3px 0 0;
  color: var(--ps-text);
  font-size: 13px;
  overflow-wrap: anywhere;
}

.handoff-mono {
  font: 12px/1.5 ui-monospace, monospace;
}

.handoff-summary-title {
  margin: 0 0 4px;
  color: var(--ps-muted);
  font-size: 12px;
}

.handoff-summary {
  margin: 0 0 14px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--ps-surface-soft);
  color: var(--ps-text);
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
}

.handoff-reply {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--ps-mint-soft);
  color: var(--ps-text);
  font-size: 13px;
  white-space: pre-wrap;
}

.handoff-error {
  color: var(--el-color-danger);
  font-size: 13px;
}

.handoff-warning {
  margin: 8px 0 0;
  color: var(--el-color-warning);
  font-size: 12px;
}

@media (max-width: 720px) {
  .handoff-detail {
    grid-template-columns: 1fr;
  }
}
</style>
