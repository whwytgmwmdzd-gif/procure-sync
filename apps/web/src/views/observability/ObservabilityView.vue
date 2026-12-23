<template>
  <el-card class="management-card observability-card">
    <template #header>
      <div class="toolbar">
        <BusinessHeading
          code="OBS"
          title="AI 运行观测"
          description="查看对话成功率、模型 TTFT、节点与工具耗时，管理用户反馈和 Bad Case 评测候选。"
        />
        <div class="toolbar-actions observability-toolbar">
          <el-date-picker
            v-model="dateRange"
            type="daterange"
            range-separator="至"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            value-format="YYYY-MM-DD"
            :clearable="false"
            class="observability-date-picker"
            @change="refreshData"
          />
          <el-button @click="goTools">工具清单</el-button>
          <el-button @click="goAudit">工具审计</el-button>
          <el-button :loading="loading" @click="refreshAll">刷新</el-button>
        </div>
      </div>
    </template>

    <div class="observability-body">
      <section class="observability-metrics" aria-label="运行指标">
        <article class="metric-card">
          <span>对话数</span>
          <strong>{{ formatNumber(summary?.runs.total) }}</strong>
          <small>
            终态 {{ formatNumber(summary?.runs.terminal) }}
            · 失败 {{ formatNumber(summary?.runs.failed) }}
            · 等待 {{ formatNumber(summary?.runs.waiting_confirmation) }}
            · 转人工 {{ formatNumber(summary?.runs.waiting_handoff) }}
          </small>
        </article>
        <article class="metric-card">
          <span>成功率</span>
          <strong>{{ formatPercent(summary?.runs.success_rate) }}</strong>
          <small>失败/中止率 {{ formatPercent(summary?.runs.failure_rate) }}</small>
        </article>
        <article class="metric-card">
          <span>平均耗时</span>
          <strong>{{ formatDuration(summary?.runs.avg_duration_ms) }}</strong>
          <small>仅统计已结束运行</small>
        </article>
        <article class="metric-card">
          <span>P95 耗时</span>
          <strong>{{ formatDuration(summary?.runs.p95_duration_ms) }}</strong>
          <small>长尾请求观察</small>
        </article>
        <article class="metric-card">
          <span>平均 TTFT</span>
          <strong>{{ formatDuration(summary?.models.avg_ttft_ms) }}</strong>
          <small>每运行首个内容 token · {{ formatNumber(summary?.models.calls) }} 次模型调用</small>
        </article>
        <article class="metric-card">
          <span>Token 总量</span>
          <strong>{{ formatNumber(summary?.models.total_tokens) }}</strong>
          <small>
            输入 {{ formatNumber(summary?.models.input_tokens) }}
            · 输出 {{ formatNumber(summary?.models.output_tokens) }}
          </small>
        </article>
        <article class="metric-card">
          <span>反馈统计</span>
          <strong>{{ formatNumber(summary?.feedback.likes) }} 赞 / {{ formatNumber(summary?.feedback.dislikes) }} 踩</strong>
          <small>{{ topReasonLabel }}</small>
        </article>
      </section>

      <section class="observability-distributions" aria-label="耗时与原因分布">
        <div class="distribution-card">
          <h3>节点耗时 Top 6</h3>
          <div v-if="summary?.nodes.length" class="distribution-list">
            <div v-for="item in summary.nodes.slice(0, 6)" :key="item.name" class="distribution-row">
              <span class="distribution-name">{{ nodeLabel(item.name) }}</span>
              <span class="distribution-time">{{ formatDuration(item.avg_ms) }}</span>
              <small>P95 {{ formatDuration(item.p95_ms) }} · {{ item.count }} 次</small>
            </div>
          </div>
          <p v-else class="empty-line">暂无节点 span。</p>
        </div>
        <div class="distribution-card">
          <h3>工具耗时与失败率 Top 6</h3>
          <div v-if="summary?.tools.distribution.length" class="distribution-list">
            <div
              v-for="item in summary.tools.distribution.slice(0, 6)"
              :key="item.name"
              class="distribution-row"
            >
              <span class="distribution-name">{{ item.name }}</span>
              <span class="distribution-time">{{ formatDuration(item.avg_ms) }}</span>
              <small>
                P95 {{ formatDuration(item.p95_ms) }} · {{ item.count }} 次
                · 失败率 {{ formatPercent(item.failure_rate) }}
              </small>
            </div>
          </div>
          <p v-else class="empty-line">暂无工具调用记录。</p>
        </div>
        <div class="distribution-card">
          <h3>点踩原因分布</h3>
          <div v-if="summary?.feedback.reasons.length" class="distribution-list">
            <div
              v-for="item in summary.feedback.reasons"
              :key="item.reason"
              class="distribution-row"
            >
              <span class="distribution-name">{{ item.label }}</span>
              <span class="distribution-time">{{ item.count }} 次</span>
              <small>编码：{{ item.reason }}</small>
            </div>
          </div>
          <p v-else class="empty-line">暂无点踩原因。</p>
        </div>
      </section>

      <section class="observability-runs">
        <div class="section-head">
          <div>
            <h2>近期运行</h2>
            <p>点击任意运行查看消息摘要、节点/模型/工具时间线与关联反馈。</p>
          </div>
          <div class="section-filters">
            <el-select
              v-model="runFilters.status"
              clearable
              placeholder="全部状态"
              class="obs-filter-select"
              @change="refreshRuns"
            >
              <el-option
                v-for="option in statusOptions"
                :key="option.value"
                :label="option.label"
                :value="option.value"
              />
            </el-select>
            <el-select
              v-model="runFilters.stopReason"
              clearable
              filterable
              placeholder="全部停止原因"
              class="obs-filter-select"
              @change="refreshRuns"
            >
              <el-option
                v-for="reason in stopReasonOptions"
                :key="reason"
                :label="stopReasonLabel(reason)"
                :value="reason"
              />
            </el-select>
          </div>
        </div>

        <div class="observability-table-wrap">
          <el-table
            v-loading="runsLoading"
            :data="runs"
            border
            height="100%"
            empty-text="暂无符合条件的运行记录"
            row-class-name="observability-clickable-row"
            @row-click="openRunDetail"
          >
            <el-table-column label="时间" width="168">
              <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="问题 / 运行" min-width="260">
              <template #default="{ row }">
                <div class="run-title">
                  <strong>{{ row.title || '未命名运行' }}</strong>
                  <span>{{ row.id.slice(0, 8) }} · {{ row.user_id || '匿名' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="112">
              <template #default="{ row }">
                <el-tag :type="statusTagType(row.status)" effect="light">
                  {{ statusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="耗时" width="104">
              <template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template>
            </el-table-column>
            <el-table-column label="Token" width="96">
              <template #default="{ row }">{{ formatNumber(row.token_total) }}</template>
            </el-table-column>
            <el-table-column label="反馈" width="116">
              <template #default="{ row }">
                <span v-if="row.feedback.likes || row.feedback.dislikes">
                  赞 {{ row.feedback.likes }} · 踩 {{ row.feedback.dislikes }}
                </span>
                <span v-else class="muted-text">—</span>
              </template>
            </el-table-column>
            <el-table-column label="停止原因" min-width="170">
              <template #default="{ row }">
                <span :class="{ 'error-text': row.status === 'failed' }">
                  {{ stopReasonLabel(row.stop_reason) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="Bad Case" width="112">
              <template #default="{ row }">
                <div v-if="row.bad_case_targets.length" class="badcase-tags">
                  <el-tag
                    v-for="target in row.bad_case_targets"
                    :key="target"
                    size="small"
                    type="warning"
                    effect="plain"
                  >
                    {{ target === 'rag' ? 'RAG' : 'Agent' }}
                  </el-tag>
                </div>
                <span v-else class="muted-text">—</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="84" fixed="right">
              <template #default="{ row }">
                <el-button size="small" @click.stop="openRunDetail(row)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <div class="observability-pagination">
          <span>共 {{ totalRuns }} 条运行</span>
          <el-pagination
            background
            layout="sizes, prev, pager, next"
            :total="totalRuns"
            :current-page="runPage.page"
            :page-size="runPage.size"
            :page-sizes="[10, 20, 50]"
            @current-change="handleRunPageChange"
            @size-change="handleRunSizeChange"
          />
        </div>
      </section>

      <section class="observability-badcases">
        <div class="section-head">
          <div>
            <h2>Bad Case 评测候选</h2>
            <p>候选不会直接修改现有 20 / 80 条基准集，导出 YAML 后需人工补齐期望字段再合入。</p>
          </div>
          <div class="section-actions">
            <el-button
              :loading="exportingTarget === 'agent'"
              :disabled="!summary?.bad_cases.agent && !summary?.bad_cases.rag"
              @click="exportCases('agent')"
            >
              导出 Agent（{{ summary?.bad_cases.agent || 0 }}）
            </el-button>
            <el-button
              :loading="exportingTarget === 'rag'"
              :disabled="!summary?.bad_cases.agent && !summary?.bad_cases.rag"
              @click="exportCases('rag')"
            >
              导出 RAG（{{ summary?.bad_cases.rag || 0 }}）
            </el-button>
            <el-button :loading="badCaseLoading" @click="loadBadCases">刷新候选</el-button>
          </div>
        </div>
        <div class="badcase-table-wrap">
          <el-table
            v-loading="badCaseLoading"
            :data="badCases"
            border
            max-height="360"
            empty-text="暂无 Bad Case 候选，可在运行详情中标记"
          >
            <el-table-column label="目标" width="92">
              <template #default="{ row }">
                <el-tag :type="row.target === 'rag' ? 'success' : 'primary'" effect="plain">
                  {{ row.target === 'rag' ? 'RAG' : 'Agent' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="问题" min-width="240">
              <template #default="{ row }">{{ row.question || '—' }}</template>
            </el-table-column>
            <el-table-column label="反馈" width="168">
              <template #default="{ row }">
                <template v-if="row.feedback_rating">
                  {{ row.feedback_rating === 1 ? '点赞' : '点踩' }}
                  · {{ reasonLabels(row.feedback_reasons || []).join('、') || '无原因' }}
                </template>
                <span v-else class="muted-text">—</span>
              </template>
            </el-table-column>
            <el-table-column label="备注" min-width="200">
              <template #default="{ row }">{{ row.note || '—' }}</template>
            </el-table-column>
            <el-table-column label="时间" width="168">
              <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="132" fixed="right">
              <template #default="{ row }">
                <el-button size="small" @click="openRunById(row.run_id)">运行</el-button>
                <el-button size="small" type="danger" plain @click="deleteBadCase(row)">移除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </section>
    </div>
  </el-card>

  <el-drawer
    v-model="detailVisible"
    size="min(1020px, 100%)"
    class="observability-drawer-shell"
    destroy-on-close
  >
    <template #header>
      <div class="observability-drawer__header">
        <span class="observability-drawer__eyebrow">AI 运行详情</span>
        <h2>{{ detail?.run.title || '运行详情' }}</h2>
        <span class="observability-drawer__id">{{ detail?.run.id || '' }}</span>
      </div>
    </template>

    <div v-loading="detailLoading" class="observability-drawer">
      <template v-if="detail">
        <div class="detail-summary">
          <div class="detail-status-line">
            <el-tag :type="statusTagType(detail.run.status)" effect="light">
              {{ statusLabel(detail.run.status) }}
            </el-tag>
            <span>{{ stopReasonLabel(detail.run.stop_reason) }}</span>
            <span>耗时 {{ formatDuration(detail.run.duration_ms) }}</span>
            <span>Token {{ formatNumber(detail.run.token_total) }}</span>
            <span>{{ detail.run.span_count }} span · {{ detail.run.tool_call_count }} 工具</span>
          </div>
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="开始时间">{{ formatDateTime(detail.run.created_at) }}</el-descriptions-item>
            <el-descriptions-item label="结束时间">{{ formatDateTime(detail.run.finished_at) }}</el-descriptions-item>
            <el-descriptions-item label="发起用户">{{ detail.run.user_id || '匿名' }}</el-descriptions-item>
            <el-descriptions-item label="会话线程">{{ detail.run.thread_id || '—' }}</el-descriptions-item>
          </el-descriptions>
          <div class="message-summary">
            <div v-for="message in detail.messages" :key="message.role" class="message-block">
              <strong>{{ message.role === 'user' ? '用户问题' : '助手回答' }}</strong>
              <p>{{ message.content || '无内容摘要' }}</p>
            </div>
          </div>
        </div>

        <section v-if="detail.errors.length" class="detail-section">
          <h3>错误信息</h3>
          <div v-for="(error, errorIndex) in detail.errors" :key="errorIndex" class="detail-error">
            <strong>{{ error.scope || 'run' }} {{ error.name || '' }}</strong>
            <span>{{ errorMessage(error) }}</span>
          </div>
        </section>

        <section class="detail-section">
          <h3>节点 / 工具 / 模型时间线</h3>
          <el-table :data="detail.timeline" border size="small" max-height="420">
            <el-table-column label="类型" width="84">
              <template #default="{ row }">
                <el-tag size="small" :type="timelineTagType(row)" effect="plain">
                  {{ timelineKindLabel(row) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="名称" min-width="176">
              <template #default="{ row }">
                <strong>{{ row.name }}</strong>
                <small v-if="row.model_name" class="timeline-sub">{{ row.model_name }}</small>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="104">
              <template #default="{ row }">
                <span :class="{ 'error-text': ['error', 'timeout', 'failed'].includes(row.status) }">
                  {{ timelineStatusLabel(row.status) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="耗时" width="94">
              <template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template>
            </el-table-column>
            <el-table-column label="TTFT" width="92">
              <template #default="{ row }">
                {{ row.ttft_ms === null || row.ttft_ms === undefined ? '—' : formatDuration(row.ttft_ms) }}
              </template>
            </el-table-column>
            <el-table-column label="Token" width="110">
              <template #default="{ row }">
                <template v-if="row.input_tokens !== null || row.output_tokens !== null || row.total_tokens !== null">
                  {{ formatNumber(row.total_tokens) }}
                  <small class="timeline-sub">入 {{ formatNumber(row.input_tokens) }} / 出 {{ formatNumber(row.output_tokens) }}</small>
                </template>
                <span v-else class="muted-text">—</span>
              </template>
            </el-table-column>
            <el-table-column label="详情" min-width="240">
              <template #default="{ row }">
                <span :class="{ 'error-text': Boolean(row.error) }">{{ timelineDetail(row) }}</span>
              </template>
            </el-table-column>
          </el-table>
        </section>

        <section class="detail-section">
          <h3>关联用户反馈</h3>
          <div v-if="detail.feedback.length" class="feedback-list">
            <article v-for="item in detail.feedback" :key="item.id" class="feedback-item">
              <div class="feedback-item__head">
                <el-tag :type="item.rating === 1 ? 'success' : 'danger'" effect="light">
                  {{ item.rating === 1 ? '点赞' : '点踩' }}
                </el-tag>
                <span>{{ item.user_id || '匿名' }}</span>
                <span>{{ formatDateTime(item.updated_at) }}</span>
              </div>
              <p v-if="item.reasons.length">原因：{{ reasonLabels(item.reasons).join('、') }}</p>
              <p v-if="item.comment">说明：{{ item.comment }}</p>
              <small>消息：{{ item.message_id }}</small>
            </article>
          </div>
          <p v-else class="empty-line">该运行暂无用户反馈。</p>
        </section>

        <section class="detail-section badcase-mark-section">
          <h3>标记 Bad Case</h3>
          <el-form label-position="top" size="small" class="badcase-form">
            <div class="badcase-form-grid">
              <el-form-item label="评测目标">
                <el-select v-model="badCaseForm.target">
                  <el-option label="Agent（cases.yaml 风格）" value="agent" />
                  <el-option label="RAG（rag_queries.yaml 风格）" value="rag" />
                </el-select>
              </el-form-item>
              <el-form-item v-if="badCaseForm.target === 'agent'" label="期望工具（逗号分隔）">
                <el-input
                  v-model="badCaseForm.expectedTools"
                  placeholder="例如 get_inventory, list_suppliers"
                />
              </el-form-item>
              <el-form-item v-else label="类别">
                <el-input v-model="badCaseForm.category" placeholder="single_turn" />
              </el-form-item>
            </div>
            <el-form-item v-if="badCaseForm.target === 'agent'" label="期望结果（可选）">
              <el-input
                v-model="badCaseForm.finalContains"
                placeholder="填写期望最终回答必须包含的文字"
              />
            </el-form-item>
            <el-form-item v-else label="参考答案（可选）">
              <el-input
                v-model="badCaseForm.referenceAnswer"
                type="textarea"
                :rows="2"
                placeholder="人工核对后填入，导出时写入 reference_answer"
              />
            </el-form-item>
            <el-form-item label="排查备注">
              <el-input
                v-model="badCaseForm.note"
                type="textarea"
                :rows="2"
                maxlength="2000"
                show-word-limit
                placeholder="说明错误现象、正确结论或待补齐的标注"
              />
            </el-form-item>
          </el-form>
          <div class="badcase-mark-actions">
            <el-button type="primary" :loading="markingBadCase" @click="markCurrentBadCase">
              保存 Bad Case 标记
            </el-button>
          </div>
          <div v-if="detail.bad_cases.length" class="detail-badcases">
            <article v-for="item in detail.bad_cases" :key="item.id" class="detail-badcase">
              <div>
                <el-tag size="small" :type="item.target === 'rag' ? 'success' : 'primary'" effect="plain">
                  {{ item.target === 'rag' ? 'RAG' : 'Agent' }}
                </el-tag>
                <span>{{ item.note || '无备注' }}</span>
              </div>
              <el-button size="small" type="danger" plain @click="deleteBadCase(item)">移除</el-button>
            </article>
          </div>
        </section>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'

import BusinessHeading from '@/components/business-heading.vue'
import {
  downloadObservabilityBadCases,
  getObservabilityRunDetail,
  getObservabilitySummary,
  listObservabilityBadCases,
  listObservabilityRuns,
  markObservabilityBadCase,
  removeObservabilityBadCase,
  type ObservabilityBadCase,
  type ObservabilityRunDetail,
  type ObservabilityRunItem,
  type ObservabilitySummary,
  type ObservabilityTimelineItem
} from '@/api/observability'
import { AI_FEEDBACK_REASONS } from '@/api/ai'
import { useUserStore } from '@/stores/user'

/** 当前登录管理员会话，所有观测接口都需要 Bearer 令牌。 */
const userStore = useUserStore()
/** 路由器实例，用于跳转到工具清单与工具审计页面。 */
const router = useRouter()
/** 是否正在刷新顶部指标和运行列表。 */
const loading = ref(false)
/** 运行列表分页加载状态。 */
const runsLoading = ref(false)
/** Bad Case 候选列表加载状态。 */
const badCaseLoading = ref(false)
/** 详情抽屉与详情加载状态。 */
const detailVisible = ref(false)
/** 单次运行详情加载状态。 */
const detailLoading = ref(false)
/** 保存或移除 Bad Case 的请求状态。 */
const markingBadCase = ref(false)
/** 当前正在导出的评测目标，避免两个下载按钮重复点击。 */
const exportingTarget = ref<'agent' | 'rag' | ''>('')
/** 顶部日期范围，默认最近七天（含今天）。 */
const dateRange = ref<[string, string]>(defaultDateRange())
/** 汇总指标响应。 */
const summary = ref<ObservabilitySummary | null>(null)
/** 近期运行列表。 */
const runs = ref<ObservabilityRunItem[]>([])
/** 满足筛选条件的运行总数。 */
const totalRuns = ref(0)
/** 运行列表名称/停止原因筛选。 */
const runFilters = reactive({
  /** 状态编码筛选。 */
  status: '',
  /** 停止原因筛选。 */
  stopReason: ''
})
/** 运行列表分页状态。 */
const runPage = reactive({
  /** 当前页码。 */
  page: 1,
  /** 每页条数。 */
  size: 20
})
/** 当前打开的运行详情。 */
const detail = ref<ObservabilityRunDetail | null>(null)
/** Bad Case 候选表。 */
const badCases = ref<ObservabilityBadCase[]>([])
/** 详情抽屉中的 Bad Case 标记草稿。 */
const badCaseForm = reactive({
  /** 导出目标评测集。 */
  target: 'agent' as 'agent' | 'rag',
  /** 排查备注。 */
  note: '',
  /** Agent 期望工具，逗号分隔。 */
  expectedTools: '',
  /** Agent 期望最终回答片段。 */
  finalContains: '',
  /** RAG 参考答案。 */
  referenceAnswer: '',
  /** RAG 类别。 */
  category: 'single_turn'
})

/** 运行状态筛选项。 */
const statusOptions = [
  /** 正常完成的运行。 */
  { value: 'completed', label: '成功' },
  /** 失败运行。 */
  { value: 'failed', label: '失败' },
  /** 取消或客户端断开的运行。 */
  { value: 'stopped', label: '中止' },
  /** 等待人工确认。 */
  { value: 'waiting_confirmation', label: '等待确认' },
  /** 仍在执行中。 */
  { value: 'running', label: '运行中' }
]

/** 停止原因筛选项，与后端状态机保持一致。 */
const stopReasonOptions = [
  'completed',
  'confirmation_pending',
  'timeout',
  'step_limit',
  'model_limit',
  'tool_limit',
  'duplicate_tool_call',
  'write_failed',
  'write_unknown',
  'cancelled',
  'client_disconnected',
  'agent_failed',
  'n8n_failed',
  'llm_unavailable',
  'llm_invalid_response',
  'unauthorized'
]

/** 格式化本地日期为 YYYY-MM-DD。 */
function dateValue(date: Date): string {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

/** 计算默认最近七天日期范围。 */
function defaultDateRange(): [string, string] {
  const end = new Date()
  const start = new Date()
  start.setDate(end.getDate() - 6)
  return [dateValue(start), dateValue(end)]
}

/** 把页面日期范围转换为后端需要的 UTC ISO 时间。 */
function queryRange(): { from: string; to: string } {
  const [startDate, endDate] = dateRange.value
  const start = new Date(`${startDate}T00:00:00`)
  const end = new Date(`${endDate}T23:59:59.999`)
  return { from: start.toISOString(), to: end.toISOString() }
}

/** 当前令牌，未登录时返回空串，由 API 层给出稳定错误。 */
function token(): string {
  return userStore.token || ''
}

/** 读取当前时间范围的指标与第一页运行。 */
async function refreshData(): Promise<void> {
  if (!token()) return
  loading.value = true
  runsLoading.value = true
  try {
    const range = queryRange()
    const [summaryResult, runsResult] = await Promise.all([
      getObservabilitySummary(range, token()),
      listObservabilityRuns(
        {
          ...range,
          status: runFilters.status || undefined,
          stop_reason: runFilters.stopReason || undefined,
          page: runPage.page,
          page_size: runPage.size
        },
        token()
      )
    ])
    summary.value = summaryResult
    runs.value = runsResult.items
    totalRuns.value = runsResult.total
    runPage.page = runsResult.page
    runPage.size = runsResult.page_size
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '加载观测数据失败')
  } finally {
    loading.value = false
    runsLoading.value = false
  }
}

/** 只刷新运行列表，保留顶部汇总避免筛选时闪烁。 */
async function refreshRuns(): Promise<void> {
  if (!token()) return
  runsLoading.value = true
  try {
    const result = await listObservabilityRuns(
      {
        ...queryRange(),
        status: runFilters.status || undefined,
        stop_reason: runFilters.stopReason || undefined,
        page: runPage.page,
        page_size: runPage.size
      },
      token()
    )
    runs.value = result.items
    totalRuns.value = result.total
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '加载运行列表失败')
  } finally {
    runsLoading.value = false
  }
}

/** 刷新 Bad Case 候选表。 */
async function loadBadCases(): Promise<void> {
  if (!token()) return
  badCaseLoading.value = true
  try {
    badCases.value = await listObservabilityBadCases(token())
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '加载 Bad Case 候选失败')
  } finally {
    badCaseLoading.value = false
  }
}

/** 刷新全部页面数据。 */
async function refreshAll(): Promise<void> {
  runPage.page = 1
  await Promise.all([refreshData(), loadBadCases()])
}

/** 改变每页条数时回到第一页重新查询。 */
function handleRunSizeChange(size: number): void {
  runPage.size = size
  runPage.page = 1
  void refreshRuns()
}

/** 翻页时重新查询运行列表。 */
function handleRunPageChange(page: number): void {
  runPage.page = page
  void refreshRuns()
}

/** 加载单次运行详情并重置 Bad Case 表单。 */
async function loadRunDetail(runId: string): Promise<void> {
  detailLoading.value = true
  try {
    detail.value = await getObservabilityRunDetail(runId, token())
    badCaseForm.target = 'agent'
    badCaseForm.note = ''
    badCaseForm.expectedTools = ''
    badCaseForm.finalContains = ''
    badCaseForm.referenceAnswer = ''
    badCaseForm.category = 'single_turn'
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '加载运行详情失败')
  } finally {
    detailLoading.value = false
  }
}

/** 点击运行行或候选表“运行”按钮打开详情抽屉。 */
function openRunDetail(row: ObservabilityRunItem): void {
  detailVisible.value = true
  void loadRunDetail(row.id)
}

/** 从 Bad Case 候选跳到对应运行详情。 */
function openRunById(runId: string): void {
  detailVisible.value = true
  void loadRunDetail(runId)
}

/** 保存当前运行的 Bad Case 标记并刷新候选表与详情。 */
async function markCurrentBadCase(): Promise<void> {
  if (!detail.value || markingBadCase.value) return
  markingBadCase.value = true
  try {
    const expectedTools = badCaseForm.expectedTools
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean)
    const expect = badCaseForm.finalContains.trim()
      ? { final_contains: badCaseForm.finalContains.trim() }
      : {}
    await markObservabilityBadCase(
      {
        runId: detail.value.run.id,
        target: badCaseForm.target,
        note: badCaseForm.note.trim(),
        expectedTools: badCaseForm.target === 'agent' ? expectedTools : [],
        expect: badCaseForm.target === 'agent' ? expect : {},
        category: badCaseForm.category.trim() || 'single_turn',
        referenceAnswer: badCaseForm.target === 'rag' ? badCaseForm.referenceAnswer.trim() : ''
      },
      token()
    )
    ElMessage.success('Bad Case 标记已保存')
    await Promise.all([loadRunDetail(detail.value.run.id), loadBadCases(), refreshData()])
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '保存 Bad Case 失败')
  } finally {
    markingBadCase.value = false
  }
}

/** 移除 Bad Case 候选，保留运行和反馈原文。 */
async function deleteBadCase(item: ObservabilityBadCase): Promise<void> {
  try {
    await removeObservabilityBadCase(item.id, token())
    ElMessage.success('Bad Case 候选已移除')
    await loadBadCases()
    if (detail.value?.run.id === item.run_id) await loadRunDetail(item.run_id)
    await refreshData()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '移除 Bad Case 失败')
  }
}

/** 下载指定目标的候选 YAML，不直接写入基准评测文件。 */
async function exportCases(target: 'agent' | 'rag'): Promise<void> {
  if (exportingTarget.value) return
  exportingTarget.value = target
  try {
    await downloadObservabilityBadCases(target, token())
    ElMessage.success(`${target === 'agent' ? 'Agent' : 'RAG'} 候选 YAML 已下载`)
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '导出 Bad Case 失败')
  } finally {
    exportingTarget.value = ''
  }
}

/** 数字格式化为千分位，空值显示占位符。 */
function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return new Intl.NumberFormat('zh-CN').format(value)
}

/** 比例显示为百分比，空样本显示占位符。 */
function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${(value * 100).toFixed(1)}%`
}

/** 毫秒转为紧凑可读耗时。 */
function formatDuration(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  if (value >= 1000) return `${(value / 1000).toFixed(2)} s`
  return `${Math.round(value)} ms`
}

/** 展示本地日期时间。 */
function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false
  }).format(date)
}

/** 运行状态中文标签。 */
function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    completed: '成功',
    failed: '失败',
    stopped: '中止',
    waiting_confirmation: '等待确认',
    running: '运行中'
  }
  return labels[status] || status || '未知'
}

/** 运行状态标签颜色。 */
function statusTagType(status: string): 'success' | 'danger' | 'info' | 'warning' | 'primary' {
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'waiting_confirmation') return 'warning'
  if (status === 'running') return 'primary'
  return 'info'
}

/** 停止原因中文标签，未知值保留编码便于排障。 */
function stopReasonLabel(reason: string): string {
  const labels: Record<string, string> = {
    completed: '正常完成',
    confirmation_pending: '等待人工确认',
    timeout: '超时',
    step_limit: '达到步数上限',
    model_limit: '达到模型调用上限',
    tool_limit: '达到工具调用上限',
    duplicate_tool_call: '重复工具调用',
    write_failed: '写入失败',
    write_unknown: '写入结果未知',
    cancelled: '用户取消',
    client_disconnected: '客户端断开',
    agent_failed: 'Agent 异常',
    n8n_failed: 'n8n 异常',
    llm_unavailable: '模型不可用',
    llm_invalid_response: '模型响应异常',
    unauthorized: '登录失效'
  }
  return labels[reason] || reason || '—'
}

/** 点踩原因编码转中文标签。 */
function reasonLabels(reasons: string[]): string[] {
  const labels = new Map(AI_FEEDBACK_REASONS.map((item) => [item.value, item.label]))
  return reasons.map((reason) => labels.get(reason as typeof AI_FEEDBACK_REASONS[number]['value']) || reason)
}

/** 最高频点踩原因的文案。 */
const topReasonLabel = computed(() => {
  const reasons = summary.value?.feedback.reasons
  if (!reasons?.length) return '暂无点踩'
  const top = reasons[0]
  return `点踩最多：${top.label}（${top.count} 次）`
})

/** LangGraph 节点中文名。 */
function nodeLabel(name: string): string {
  const labels: Record<string, string> = {
    prepare: 'prepare 准备',
    decide: 'decide 模型决策',
    tools: 'tools 工具执行',
    await_confirmation: 'await_confirmation 等待确认',
    apply_confirmation: 'apply_confirmation 应用确认',
    finalize: 'finalize 收尾',
    'n8n.agent': 'n8n Agent 调用'
  }
  return labels[name] || name
}

/** 时间线条目类别标签。 */
function timelineKindLabel(row: ObservabilityTimelineItem): string {
  const labels: Record<string, string> = {
    node: '节点',
    model: '模型',
    retrieval: '检索',
    tool: '工具'
  }
  return labels[row.span_kind] || row.span_kind
}

/** 时间线条目类别颜色。 */
function timelineTagType(
  row: ObservabilityTimelineItem
): 'primary' | 'success' | 'warning' | 'info' {
  if (row.span_kind === 'model') return 'primary'
  if (row.span_kind === 'tool') return 'success'
  if (row.span_kind === 'retrieval') return 'warning'
  return 'info'
}

/** 时间线状态中文标签。 */
function timelineStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    ok: '成功',
    error: '失败',
    timeout: '超时',
    fallback: '已回退',
    interrupted: '等待确认',
    pending_confirmation: '等待确认',
    confirmed: '已确认',
    confirm_failed: '确认失败',
    confirm_unknown: '确认结果未知',
    forbidden: '无权限',
    invalid_arguments: '参数错误'
  }
  return labels[status] || status
}

/** 提取结构化错误的中文说明。 */
function errorMessage(error: Record<string, unknown>): string {
  const detail = error.error
  if (detail && typeof detail === 'object') {
    const object = detail as Record<string, unknown>
    const message = object.message || object.code || object.type
    if (typeof message === 'string' && message) return message
  }
  if (typeof error.message === 'string') return error.message
  return JSON.stringify(error)
}

/** 时间线“详情”列摘要。 */
function timelineDetail(row: ObservabilityTimelineItem): string {
  if (row.error) return errorMessage(row.error)
  if (row.span_kind === 'model') {
    return `${row.model_name || '模型'} · ${row.prompt_version || '未记录提示词版本'}`
  }
  if (row.span_kind === 'tool') {
    return `${row.source_scope || '内部工具'}${row.result_ref ? ` · ${row.result_ref}` : ''}`
  }
  return JSON.stringify(row.attributes || {})
}

onMounted(() => {
  void refreshAll()
})

/** 跳转到 AI 工具与回执页。 */
function goTools(): void {
  void router.push('/ai/tools')
}

/** 跳转到 AI 工具审计页。 */
function goAudit(): void {
  void router.push('/ai/audit')
}
</script>

<style scoped>
.observability-card :deep(.el-card__body) {
  padding-top: 14px;
}
.observability-toolbar {
  gap: 8px;
}
.observability-date-picker {
  width: 250px;
}
.observability-body {
  display: grid;
  gap: 18px;
}
.observability-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px;
}
.metric-card {
  display: grid;
  gap: 5px;
  padding: 14px 15px;
  border: 1px solid var(--ps-line);
  border-radius: 14px;
  background: var(--ps-surface-soft);
  box-shadow: var(--ps-shadow-sm);
}
.metric-card > span {
  color: var(--ps-muted);
  font-size: 12px;
}
.metric-card > strong {
  color: var(--ps-ink);
  font-size: 23px;
  line-height: 1.25;
  letter-spacing: -.02em;
}
.metric-card > small {
  color: var(--ps-muted);
  font-size: 11px;
  line-height: 1.5;
}
.observability-distributions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.distribution-card {
  padding: 14px 15px;
  border: 1px solid var(--ps-line);
  border-radius: 14px;
  background: var(--ps-surface);
}
.distribution-card h3,
.detail-section h3 {
  margin: 0 0 10px;
  color: var(--ps-ink);
  font-size: 14px;
}
.distribution-list {
  display: grid;
  gap: 9px;
}
.distribution-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 2px 10px;
  align-items: baseline;
}
.distribution-name {
  overflow: hidden;
  color: var(--ps-text);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.distribution-time {
  color: var(--ps-mint-strong);
  font-size: 12px;
  font-weight: 650;
}
.distribution-row small {
  grid-column: 1 / -1;
  color: var(--ps-muted);
  font-size: 11px;
}
.empty-line {
  margin: 0;
  color: var(--ps-muted);
  font-size: 12px;
}
.section-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 10px;
}
.section-head h2 {
  margin: 0;
  color: var(--ps-ink);
  font-size: 16px;
}
.section-head p {
  margin: 4px 0 0;
  color: var(--ps-muted);
  font-size: 12px;
}
.section-filters,
.section-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}
.obs-filter-select {
  width: 170px;
}
.observability-table-wrap {
  height: min(440px, 55vh);
  overflow: hidden;
  border: 1px solid var(--ps-line);
  border-radius: 13px;
}
.badcase-table-wrap {
  overflow: hidden;
  border: 1px solid var(--ps-line);
  border-radius: 13px;
}
.observability-clickable-row {
  cursor: pointer;
}
.run-title {
  display: grid;
  gap: 3px;
}
.run-title strong {
  overflow: hidden;
  color: var(--ps-ink);
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.run-title span,
.muted-text,
.timeline-sub {
  color: var(--ps-muted);
  font-size: 11px;
}
.error-text {
  color: var(--el-color-danger);
}
.badcase-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.observability-pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
  color: var(--ps-muted);
  font-size: 12px;
}
.observability-drawer__header {
  display: grid;
  gap: 3px;
}
.observability-drawer__eyebrow {
  color: var(--ps-mint-strong);
  font: 650 11px/1.4 ui-monospace, monospace;
  letter-spacing: .08em;
}
.observability-drawer__header h2 {
  margin: 0;
  color: var(--ps-ink);
  font-size: 18px;
}
.observability-drawer__id {
  color: var(--ps-muted);
  font-size: 11px;
}
.observability-drawer {
  display: grid;
  gap: 18px;
  min-height: 220px;
}
.detail-summary {
  display: grid;
  gap: 12px;
}
.detail-status-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  color: var(--ps-muted);
  font-size: 12px;
}
.message-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.message-block {
  min-width: 0;
  padding: 11px 12px;
  border: 1px solid var(--ps-line-soft);
  border-radius: 11px;
  background: var(--ps-surface-soft);
}
.message-block strong {
  color: var(--ps-muted);
  font-size: 12px;
}
.message-block p {
  max-height: 180px;
  margin: 6px 0 0;
  overflow: auto;
  color: var(--ps-text);
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.detail-section {
  display: grid;
  gap: 10px;
}
.detail-filter {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  color: var(--ps-muted);
  font-size: 12px;
}
.timeline-table .el-table__cell {
  padding: 6px 0;
}
.observability-empty {
  margin: 0;
  padding: 12px;
  color: var(--ps-muted);
  font-size: 12px;
}
.feedback-list,
.detail-badcases {
  display: grid;
  gap: 9px;
}
.feedback-item {
  padding: 10px 12px;
  border: 1px solid var(--ps-line-soft);
  border-radius: 11px;
  background: var(--ps-surface-soft);
}
.feedback-item__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 9px;
  color: var(--ps-muted);
  font-size: 11px;
}
.feedback-item p {
  margin: 7px 0 0;
  color: var(--ps-text);
  font-size: 13px;
  white-space: pre-wrap;
}
.feedback-item small {
  display: block;
  margin-top: 7px;
  color: var(--ps-muted);
  font-size: 11px;
}
.badcase-mark-section {
  padding-top: 4px;
  border-top: 1px solid var(--ps-line);
}
.badcase-form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.badcase-form :deep(.el-form-item) {
  margin-bottom: 10px;
}
.badcase-mark-actions {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 10px;
}
.detail-badcase {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 10px;
  border: 1px solid var(--ps-line-soft);
  border-radius: 10px;
  background: var(--ps-surface-soft);
  font-size: 12px;
}
.detail-badcase > div {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
@media (max-width: 960px) {
  .observability-distributions {
    grid-template-columns: 1fr;
  }
  .section-head {
    align-items: flex-start;
    flex-direction: column;
  }
  .section-filters,
  .section-actions {
    justify-content: flex-start;
  }
}
@media (max-width: 720px) {
  .observability-toolbar {
    width: 100%;
    flex-wrap: wrap;
  }
  .observability-date-picker {
    width: 100%;
  }
  .message-summary,
  .badcase-form-grid {
    grid-template-columns: 1fr;
  }
  .observability-pagination {
    align-items: flex-start;
    flex-direction: column;
  }
  .badcase-form-grid {
    gap: 0;
  }
}
</style>
