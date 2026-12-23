<template>
  <Teleport to="body" :disabled="standalone">
    <button
      v-if="!standalone && !opened"
      class="ai-launcher"
      type="button"
      aria-label="打开 AI 助手"
      title="打开 AI 助手"
      @click="opened = true"
    >
      <svg viewBox="0 0 32 32" aria-hidden="true">
        <defs>
          <linearGradient id="ai-launcher-bubble" x1="6" y1="5" x2="25" y2="27" gradientUnits="userSpaceOnUse">
            <stop stop-color="#7ee2ce" />
            <stop offset="1" stop-color="#3a9f92" />
          </linearGradient>
        </defs>
        <path class="ai-launcher__bubble" d="M7.2 7.3h17.4a3.4 3.4 0 0 1 3.4 3.4v8.2a3.4 3.4 0 0 1-3.4 3.4h-8.1l-5.8 4.1.9-4.1H7.2a3.4 3.4 0 0 1-3.4-3.4v-8.2a3.4 3.4 0 0 1 3.4-3.4Z" />
        <path class="ai-launcher__line" d="M10.2 13h8.9M10.2 17h5.8" />
        <path class="ai-launcher__spark" d="m24.2 4 .7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7.7-1.9Z" />
        <circle class="ai-launcher__node" cx="22.9" cy="17.1" r="1.65" />
      </svg>
    </button>
    <section
      v-else
      ref="panelElement"
      :class="['ai-panel', { 'is-fullscreen': isFullscreen, 'is-standalone': standalone }]"
      role="dialog"
      aria-label="AI 助手"
      aria-modal="false"
    >
      <header class="ai-header">
        <div>
          <div class="ai-header-title">
            <strong>AI 助手</strong>
            <span
              class="ai-skill-badge"
              :title="selectedSkill ? selectedSkill.knowledge_scope_summary : '默认通用助手'"
            >
              {{ selectedSkill ? `${selectedSkill.name} · v${selectedSkill.version}` : '通用' }}
            </span>
          </div>
          <small>工具调用 · 知识库引用 · 写操作需确认</small>
        </div>
        <div class="ai-header-actions">
          <button
            type="button"
            class="ai-header-icon"
            aria-label="新建对话"
            title="新建对话"
            :disabled="loading"
            @click="startNewConversation"
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          <button
            type="button"
            class="ai-header-icon"
            aria-label="历史会话"
            title="历史会话"
            @click="toggleHistory"
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M4 12a8 8 0 1 0 2.3-5.7L4 8.5M4 4v4.5h4.5M12 8v4l3 2" />
            </svg>
          </button>
          <button
            type="button"
            class="ai-header-icon"
            aria-label="长期记忆"
            title="长期记忆"
            @click="openMemoryDialog"
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 4a4 4 0 0 1 4 4v.4a3.6 3.6 0 0 1 2.4 3.4c0 1.3-.7 2.4-1.7 3.1A3.6 3.6 0 0 1 13 19h-1a4 4 0 0 1-4-4 4 4 0 0 1-2.2-3.6A3.6 3.6 0 0 1 8 7.6V8a4 4 0 0 1 4-4Z" />
              <path d="M9 10h6M9 13.5h4" />
            </svg>
          </button>
          <button
            v-if="!standalone"
            type="button"
            class="ai-header-icon ai-fullscreen"
            :aria-label="isFullscreen ? '退出全屏' : '全屏显示 AI 助手'"
            :title="isFullscreen ? '退出全屏' : '全屏'"
            @click="toggleFullscreen"
          >
            <svg v-if="isFullscreen" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" />
            </svg>
            <svg v-else viewBox="0 0 24 24" aria-hidden="true">
              <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />
            </svg>
          </button>
          <button v-if="!standalone" type="button" class="ai-close" aria-label="关闭 AI 助手" @click="close">×</button>
        </div>
      </header>
      <aside v-if="historyOpen" class="ai-history" aria-label="历史会话列表">
        <div class="ai-history-head">
          <strong>历史会话</strong>
          <button type="button" aria-label="关闭历史会话" @click="historyOpen = false">×</button>
        </div>
        <p v-if="historyError" class="ai-error">{{ historyError }}</p>
        <p v-else-if="historyLoading" class="ai-history-empty">正在加载历史会话…</p>
        <p v-else-if="!conversations.length" class="ai-history-empty">还没有可恢复的会话。</p>
        <ul v-else class="ai-history-list">
          <li
            v-for="conversation in conversations"
            :key="conversation.id"
            :class="{ active: conversation.id === activeConversationId }"
          >
            <button
              type="button"
              class="ai-history-entry"
              :disabled="historyLoading || loading"
              @click="loadConversation(conversation)"
            >
              <strong>{{ conversation.title }}</strong>
              <small>
                {{ formatConversationTime(conversation.updatedAt) }}
                · {{ conversation.messageCount }} 条消息
              </small>
            </button>
            <button
              type="button"
              class="ai-history-delete"
              :aria-label="`删除会话：${conversation.title}`"
              title="删除会话"
              @click="removeConversation(conversation)"
            >
              ×
            </button>
          </li>
        </ul>
      </aside>
      <div ref="messagesElement" class="ai-messages" aria-live="polite">
        <p v-if="!messages.length" class="ai-hint">
          可以问库存、供应商或申请状态。创建供应商、物料或采购单时，助手会先收集并核对信息，确认后才写入系统。
        </p>
        <article v-for="(message, index) in messages" :key="index" :class="['ai-message', message.role]">
          <div class="ai-message-head">
            <strong>{{ message.role === 'user' ? '你' : 'AI 助手' }}</strong>
            <small v-if="message.skill" class="ai-message-skill">
              {{ message.skill.name }} · v{{ message.skill.version }}
            </small>
          </div>
          <ol v-if="message.tools?.length" class="ai-tools">
            <li v-for="tool in message.tools" :key="tool.id" :class="['ai-tool', tool.status]">
              <span class="ai-tool-dot" aria-hidden="true" />
              <span>{{ tool.label }}</span>
              <small>{{ tool.detail }}</small>
            </li>
          </ol>
          <p v-if="message.content && message.role === 'user'">{{ message.content }}</p>
          <div v-else-if="message.content" class="ai-markdown" v-html="renderMarkdown(message.content)" />
          <p v-else-if="message.role === 'assistant' && loading && !message.confirmation" class="ai-thinking">
            正在处理…
          </p>

          <div v-if="message.confirmation" class="ai-confirm">
            <div class="ai-confirm-head">
              <strong>{{ message.confirmation.draft.action ? '待确认审批' : '待确认创建' }}</strong>
              <small>确认前不会写入系统</small>
            </div>
            <p class="ai-confirm-title">{{ message.confirmation.draft.title }}</p>
            <p v-if="message.confirmation.draft.reason" class="ai-confirm-reason">{{ message.confirmation.draft.reason }}</p>
            <p v-if="message.confirmation.draft.request_no" class="ai-confirm-reason">
              申请单号：{{ message.confirmation.draft.request_no }}
              <span v-if="message.confirmation.draft.status_label"> · {{ message.confirmation.draft.status_label }}</span>
            </p>
            <table v-if="message.confirmation.draft.items?.length">
              <thead>
                <tr><th>物料</th><th>数量</th><th>单价</th><th>金额</th></tr>
              </thead>
              <tbody>
                <tr v-for="item in message.confirmation.draft.items" :key="item.material_id">
                  <td>
                    {{ item.material_name }}
                    <small v-if="item.material_code">（{{ item.material_code }}）</small>
                  </td>
                  <td>{{ item.quantity }} {{ item.unit || '' }}</td>
                  <td>{{ formatMoney(item.unit_price) }}</td>
                  <td>{{ formatMoney(item.amount) }}</td>
                </tr>
              </tbody>
            </table>
            <p v-if="message.confirmation.draft.total_amount !== undefined" class="ai-confirm-total">
              预计合计：{{ formatMoney(message.confirmation.draft.total_amount) }}
            </p>
            <p v-if="message.confirmation.draft.supplier_name" class="ai-confirm-supplier">
              意向供应商：{{ message.confirmation.draft.supplier_name }}
            </p>
            <p v-if="message.confirmation.draft.action_label" class="ai-confirm-supplier">
              审批动作：{{ message.confirmation.draft.action_label }}
              <span v-if="message.confirmation.draft.applicant"> · 申请人：{{ message.confirmation.draft.applicant }}</span>
            </p>
            <p v-if="message.confirmation.draft.comment" class="ai-confirm-reason">
              审批意见：{{ message.confirmation.draft.comment }}
            </p>
            <p v-if="message.confirmation.handoff_required" class="ai-warning" role="status">
              {{ handoffMessage(message.confirmation.handoff_reasons) }}
            </p>
            <div class="ai-confirm-actions">
              <button type="button" @click="cancelConfirmation(index)">取消</button>
              <button type="button" :disabled="confirming || loading" @click="confirmDraft(index)">
                {{ message.confirmation.draft.action ? '确认审批' : '确认创建' }}
              </button>
            </div>
            <p v-if="message.confirmError" class="ai-error" role="alert">
              {{ message.confirmError }}
              <button type="button" class="ai-link" @click="retry(index)">重新生成草案</button>
            </p>
          </div>
          <div v-if="message.handoff" class="ai-handoff-card" role="status">
            <div class="ai-handoff-head">
              <strong>已转人工</strong>
              <small>{{ message.handoff.status_label || handoffStatusLabel(message.handoff.status) }}</small>
            </div>
            <p class="ai-handoff-meta">
              {{ message.handoff.reason_label || message.handoff.reason }}
              <span v-if="message.handoff.department"> · {{ message.handoff.department }}</span>
            </p>
            <p v-if="message.handoff.summary" class="ai-handoff-summary">{{ message.handoff.summary }}</p>
            <small>上下文已保留在检查点，人工回复后会写入本会话历史。</small>
          </div>
          <p v-if="message.confirmedRequest" class="ai-success">
            已完成{{ message.confirmedLabel || '采购申请创建' }}
            {{ message.confirmedRequest.requestNo }}（{{ statusLabel(message.confirmedRequest.status) }}）。
          </p>
          <p v-if="message.error" class="ai-error" role="alert">
            {{ message.error }}
            <button
              v-if="message.errorOwner !== 'permission'"
              type="button"
              class="ai-link"
              @click="retry(index)"
            >{{ errorActionLabel(message.errorOwner) }}</button>
          </p>
          <p v-if="message.warning" class="ai-warning" role="status">{{ message.warning }}</p>
          <ul v-if="message.content && message.sources?.length" class="ai-sources">
            <li v-for="(source, sourceIndex) in message.sources" :key="`${source.filename}-${source.chunkIndex}`">
              {{ source.kind === 'business' ? '数据' : '知识' }} [{{ sourceIndex + 1 }}]
              · {{ source.filename }}（片段 {{ source.chunkIndex + 1 }}）
              <span>{{ Math.round(source.similarity * 100) }}%</span>
            </li>
          </ul>
          <small v-if="message.memoryCount" class="ai-memory-note">
            已参考 {{ message.memoryCount }} 条长期记忆
          </small>
          <div
            v-if="message.role === 'assistant' && message.content && accessToken()"
            class="ai-feedback"
            aria-label="回答反馈"
          >
            <button
              type="button"
              :class="{ active: message.feedback?.rating === 1 }"
              :aria-pressed="message.feedback?.rating === 1"
              :disabled="loading || feedbackLoading"
              title="有帮助"
              @click="toggleLike(index)"
            >
              赞 · 有帮助
            </button>
            <button
              type="button"
              :class="{ active: message.feedback?.rating === -1 }"
              :aria-pressed="message.feedback?.rating === -1"
              :disabled="loading || feedbackLoading"
              title="点击选择原因，可修改或撤销"
              @click="openDislikeDialog(index)"
            >
              踩 · 待改进
            </button>
            <small v-if="message.feedback">
              {{ message.feedback.rating === 1 ? '已点赞' : '已提交点踩原因' }}
            </small>
          </div>
        </article>
        <p v-if="warning" class="ai-warning" role="status">{{ warning }}</p>
      </div>
      <form class="ai-form" @submit.prevent="send">
        <div class="ai-skill-picker">
          <label for="ai-skill">技能</label>
          <el-select
            id="ai-skill"
            v-model="selectedSkillId"
            class="ai-skill-select"
            size="small"
            placeholder="通用"
            aria-label="选择技能"
            :disabled="loading || skillsLoading"
          >
            <el-option label="通用（不选技能）" value="" />
            <el-option
              v-for="skill in skills"
              :key="skill.id"
              :label="`${skill.name} · v${skill.version}`"
              :value="skill.id"
            />
          </el-select>
          <small class="ai-skill-desc">
            {{ selectedSkill ? selectedSkill.description : '默认通用助手，不限制技能范围。' }}
          </small>
        </div>
        <label for="ai-question">你的问题</label>
        <textarea id="ai-question" v-model="input" placeholder="例如：抗磨液压油库存还剩多少，不够的话帮我建一条采购申请"
          :disabled="loading" maxlength="4000" rows="3" />
        <div class="ai-actions">
          <button v-if="loading" type="button" @click="stop">停止生成</button>
          <button type="submit" :disabled="loading || !input.trim()">发送</button>
        </div>
      </form>
    </section>
    <el-dialog
      v-model="feedbackDialog.visible"
      title="反馈问题"
      width="min(480px, 92vw)"
      append-to-body
      destroy-on-close
    >
      <p class="ai-feedback-dialog__hint">请选择本次回答的问题，可补充文字说明。</p>
      <el-checkbox-group v-model="feedbackDialog.reasons" class="ai-feedback-dialog__reasons">
        <el-checkbox
          v-for="option in AI_FEEDBACK_REASONS"
          :key="option.value"
          :value="option.value"
        >
          {{ option.label }}
        </el-checkbox>
      </el-checkbox-group>
      <el-input
        v-model="feedbackDialog.comment"
        type="textarea"
        :rows="3"
        maxlength="300"
        show-word-limit
        placeholder="可选：补充错误细节或期望答案"
      />
      <template #footer>
        <el-button
          v-if="activeFeedback"
          plain
          :loading="feedbackLoading"
          @click="revokeFeedbackFromDialog"
        >
          撤销反馈
        </el-button>
        <el-button @click="feedbackDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="feedbackLoading" @click="submitDislike">
          保存反馈
        </el-button>
      </template>
    </el-dialog>
    <el-dialog
      v-model="memoryDialog.visible"
      title="长期记忆"
      width="min(560px, 94vw)"
      append-to-body
      destroy-on-close
    >
      <div class="ai-memory-head">
        <div>
          <strong>启用长期记忆</strong>
          <small>关闭后不再检索注入，也不会自动写入；已有记忆仍保留并可删除。</small>
        </div>
        <el-switch
          v-model="memoryDialog.enabled"
          :loading="memorySaving"
          aria-label="启用长期记忆"
          @change="saveMemorySwitch"
        />
      </div>
      <p v-if="memoryDialog.error" class="ai-error" role="alert">{{ memoryDialog.error }}</p>
      <form class="ai-memory-form" @submit.prevent="submitMemory">
        <el-select v-model="memoryDialog.kind" aria-label="记忆类型">
          <el-option
            v-for="option in AI_MEMORY_KINDS"
            :key="option.value"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
        <el-input
          v-model="memoryDialog.content"
          type="textarea"
          :rows="2"
          maxlength="500"
          show-word-limit
          placeholder="例如：采购申请默认走加急审批"
        />
        <el-button type="primary" native-type="submit" :loading="memorySaving">
          添加
        </el-button>
      </form>
      <div class="ai-memory-tools">
        <el-input v-model="memoryDialog.keyword" placeholder="按关键词清理" clearable />
        <el-button :disabled="!memoryDialog.keyword.trim() || memorySaving" @click="clearMemoryByKeyword">
          清理匹配项
        </el-button>
        <el-button type="danger" plain :disabled="!memoryItems.length || memorySaving" @click="clearAllMemories">
          清空全部
        </el-button>
      </div>
      <p v-if="memoryLoading" class="ai-memory-empty">正在加载长期记忆…</p>
      <p v-else-if="!memoryItems.length" class="ai-memory-empty">
        还没有长期记忆，可在上方手动添加，或直接对助手说“记住我的偏好”。
      </p>
      <ul v-else class="ai-memory-list">
        <li v-for="item in memoryItems" :key="item.id">
          <div>
            <span class="ai-memory-kind">{{ item.kind_label }}</span>
            <p>{{ item.content }}</p>
            <small>
              {{ item.source === 'agent' ? '助手写入' : '手动添加' }}
              · {{ formatMemoryTime(item.updated_at) }}
            </small>
          </div>
          <button
            type="button"
            class="ai-memory-remove"
            :aria-label="`删除记忆：${item.content}`"
            title="删除这条记忆"
            @click="removeMemory(item)"
          >
            ×
          </button>
        </li>
      </ul>
    </el-dialog>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  AI_FEEDBACK_REASONS,
  AI_MEMORY_KINDS,
  cancelAiDraft,
  clearAiMemories,
  confirmAiDraft,
  createAiMemory,
  deleteAiConversation,
  deleteAiMemory,
  getAiConversation,
  getAiMemorySettings,
  listAiConversations,
  listAiMemories,
  listAiSkills,
  listMyAiFeedback,
  revokeAiFeedback,
  saveAiFeedback,
  saveAiMemorySettings,
  streamAiChat,
  type AiConversationSummary,
  type AiFeedbackReason,
  type AiHandoff,
  type AiMessage,
  type AiMemory,
  type AiMemoryKind,
  type AiSkill,
  type AiToolResultEvent
} from '@/api/ai'
import { useUserStore } from '@/stores/user'
import { renderMarkdown } from '@/utils/markdown'

/** 独立问答页复用同一聊天逻辑，但不需要浮动入口、关闭按钮和页面滚动锁。 */
const props = withDefaults(defineProps<{ standalone?: boolean }>(), { standalone: false })
/** 模板中使用的只读独立页状态。 */
const standalone = computed(() => props.standalone)
/** 浮层开关，首页与后台共用单个实例。 */
const opened = ref(props.standalone)
/** AI 面板 DOM，用于调用浏览器原生全屏能力。 */
const panelElement = ref<HTMLElement | null>(null)
/** 全屏状态；原生 API 不可用时使用同一状态切换到 CSS 全屏。 */
const isFullscreen = ref(false)
/** 打开浮层前的页面滚动位置，关闭时原样恢复。 */
let lockedScrollY = 0
/** 打开浮层时冻结页面滚动，仅保留消息区自身滚动。 */
watch(opened, (open) => {
  /** 页面原本有纵向滚动条时，补偿锁定后的宽度避免内容横向跳动。 */
  const scrollbarGap = open && !standalone.value
    ? Math.max(0, window.innerWidth - document.documentElement.clientWidth)
    : 0
  document.body.style.setProperty('--ai-scrollbar-gap', `${scrollbarGap}px`)
  if (open) {
    // 独立页本身就是完整视口，不再固定 body，避免影响页面切换。
    if (!standalone.value) {
      lockedScrollY = window.scrollY
      document.body.style.top = `-${lockedScrollY}px`
      document.body.classList.add('ai-panel-open')
    }
    if (!historyInitialized) {
      historyInitialized = true
      void refreshConversations(true)
      void refreshSkills()
    }
  } else if (!standalone.value) {
    document.body.classList.remove('ai-panel-open')
    document.body.style.top = ''
    window.scrollTo(0, lockedScrollY)
    lockedScrollY = 0
    historyOpen.value = false
  }
})
/** 当前输入仅保存在内存，不写浏览器存储。 */
const input = ref('')
/** 当前账号可用技能列表，打开助手时按权限拉取。 */
const skills = ref<AiSkill[]>([])
/** 技能列表加载状态，加载期间禁用技能选择避免误操作。 */
const skillsLoading = ref(false)
/** 当前选择的技能标识；空串表示通用、不选择技能。 */
const selectedSkillId = ref('')
/** 当前选中的技能模板，用于页头标签与输入区简介展示。 */
const selectedSkill = computed(() =>
  skills.value.find((item) => item.id === selectedSkillId.value)
)
/** 历史消息随退出登录卸载而清除，避免跨账号残留。 */
const messages = ref<AiMessage[]>([])
/** 当前登录账号可见的历史会话摘要。 */
const conversations = ref<AiConversationSummary[]>([])
/** 历史会话浮层开关，不改变当前聊天内容。 */
const historyOpen = ref(false)
/** 历史列表或会话详情加载状态。 */
const historyLoading = ref(false)
/** 历史接口失败时展示的可读错误。 */
const historyError = ref('')
/** 当前会话 UUID，同时作为 FastAPI 和 n8n 的稳定线程标识。 */
const activeConversationId = ref('')
/** 首次打开助手时只自动恢复最近会话一次。 */
let historyInitialized = false
/** 生成期间禁止重复发送以保持消息顺序。 */
const loading = ref(false)
/** 确认创建期间禁用重复点击，避免重复提交。 */
const confirming = ref(false)
/** 知识库不可用等非致命提示，不阻断对话。 */
const warning = ref('')
/** 点踩弹窗状态；保存后可在同一弹窗修改或撤销。 */
const feedbackDialog = ref<{
  /** 弹窗是否显示。 */
  visible: boolean
  /** 当前反馈对应的助手消息下标。 */
  messageIndex: number
  /** 选中的点踩原因编码。 */
  reasons: AiFeedbackReason[]
  /** 用户补充的文字说明。 */
  comment: string
}>({
  visible: false,
  messageIndex: -1,
  reasons: [],
  comment: ''
})
/** 反馈提交或撤销期间禁用重复点击。 */
const feedbackLoading = ref(false)
/** 弹窗当前目标消息已有的反馈，用于显示“撤销反馈”。 */
const activeFeedback = computed(() => {
  const message = messages.value[feedbackDialog.value.messageIndex]
  return message?.feedback
})
/** 长期记忆弹窗状态；打开时再按需读取开关和列表。 */
const memoryDialog = ref<{
  /** 弹窗是否显示。 */
  visible: boolean
  /** 当前开关状态，与服务端保持同步。 */
  enabled: boolean
  /** 手动新增时选择的记忆类型。 */
  kind: AiMemoryKind
  /** 手动新增的正文。 */
  content: string
  /** 按关键词清理的输入。 */
  keyword: string
  /** 弹窗内展示的可读错误。 */
  error: string
}>({
  visible: false,
  enabled: true,
  kind: 'preference',
  content: '',
  keyword: '',
  error: ''
})
/** 当前账号的长期记忆列表，只在本账号内展示。 */
const memoryItems = ref<AiMemory[]>([])
/** 记忆列表加载状态。 */
const memoryLoading = ref(false)
/** 开关切换或记忆增删期间禁用重复点击。 */
const memorySaving = ref(false)
/** 流式追加后保持视口跟随最新消息。 */
const messagesElement = ref<HTMLElement | null>(null)
/** 当前登录态，工具调用需要把令牌转发给 AI 服务。 */
const userStore = useUserStore()
/** 取消控制器同时中止浏览器读取与服务端上游调用。 */
let controller: AbortController | null = null

/** 停止当前生成，保留已经收到的文字。 */
function stop(): void {
  controller?.abort()
}

/** 同步浏览器原生全屏状态，兼容用户按 Esc 退出的情况。 */
function syncFullscreenState(): void {
  isFullscreen.value = Boolean(document.fullscreenElement)
}

/** 切换原生全屏；环境不支持或调用失败时回退为页面内全屏。 */
async function toggleFullscreen(): Promise<void> {
  try {
    if (document.fullscreenElement) {
      await document.exitFullscreen()
    } else if (panelElement.value?.requestFullscreen) {
      await panelElement.value.requestFullscreen()
    } else {
      isFullscreen.value = !isFullscreen.value
    }
  } catch {
    isFullscreen.value = !isFullscreen.value
  }
}

/** 兼容仅使用 Esc 退出 CSS 回退全屏的浏览器。 */
function handleFullscreenKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && isFullscreen.value && !document.fullscreenElement) {
    isFullscreen.value = false
  }
}

/** 关闭时先退出全屏，再释放正在进行的连接。 */
async function close(): Promise<void> {
  if (document.fullscreenElement) {
    await document.exitFullscreen().catch(() => undefined)
  }
  isFullscreen.value = false
  stop()
  opened.value = false
}

/** 当前登录令牌，未登录时不带 Authorization。 */
function accessToken(): string | undefined {
  return userStore.token || undefined
}

/** 生成尚未持久化消息的本地稳定标识，保证反馈请求能落在同一消息上。 */
function localMessageId(index: number): string {
  const random = Math.random().toString(36).slice(2, 8)
  return `local-${Date.now()}-${index}-${random}`
}

/** 拉取当前用户的反馈并按消息 ID 回填；新会话线程与历史会话 ID 可能不同，不能按线程过滤。 */
async function hydrateFeedback(items: AiMessage[]): Promise<void> {
  if (!items.length || !accessToken()) return
  try {
    const feedbackItems = await listMyAiFeedback('', accessToken())
    const byMessage = new Map(feedbackItems.map((item) => [item.messageId, item]))
    for (const message of items) {
      if (message.id && byMessage.has(message.id)) {
        message.feedback = byMessage.get(message.id)
      }
    }
  } catch {
    // 反馈回显属于增强信息，接口暂时不可用时仍允许继续浏览和提问。
  }
}

/** 拉取当前账号可用技能；失败时退回通用模式，不阻断对话。 */
async function refreshSkills(): Promise<void> {
  if (skillsLoading.value) return
  skillsLoading.value = true
  try {
    skills.value = await listAiSkills(accessToken())
    // 已选技能若因权限变化不再可用，立即回退通用，避免下一轮请求被拒绝。
    if (
      selectedSkillId.value
      && !skills.value.some((item) => item.id === selectedSkillId.value)
    ) {
      selectedSkillId.value = ''
    }
  } catch {
    skills.value = []
  } finally {
    skillsLoading.value = false
  }
}

/** 把历史会话更新时间格式化为紧凑的本地日期。 */
function formatConversationTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  }).format(date)
}

/**
 * 刷新当前账号的会话列表，首次打开时可恢复最近一条记录。
 * @param restoreLatest 是否在没有当前消息时自动加载最近会话
 */
async function refreshConversations(restoreLatest = false): Promise<void> {
  if (!accessToken()) {
    conversations.value = []
    return
  }
  try {
    conversations.value = await listAiConversations(accessToken())
    historyError.value = ''
    if (
      restoreLatest
      && !messages.value.length
      && !loading.value
      && !activeConversationId.value
      && conversations.value[0]
    ) {
      await loadConversation(conversations.value[0])
    }
  } catch (cause) {
    historyError.value = cause instanceof Error ? cause.message : '加载历史会话失败'
  }
}

/** 打开或收起历史会话浮层，打开时重新拉取最新列表。 */
function toggleHistory(): void {
  historyOpen.value = !historyOpen.value
  if (historyOpen.value) void refreshConversations()
}

/** 新建会话时只清空当前视图，新 UUID 由服务端首轮聊天生成。 */
function startNewConversation(): void {
  if (loading.value) return
  stop()
  messages.value = []
  activeConversationId.value = ''
  selectedSkillId.value = ''
  warning.value = ''
  historyError.value = ''
  historyOpen.value = false
}

/**
 * 加载一条历史会话并恢复消息、来源和告警。
 * @param conversation 要打开的历史会话摘要
 */
async function loadConversation(conversation: AiConversationSummary): Promise<void> {
  if (loading.value || historyLoading.value) return
  historyLoading.value = true
  historyError.value = ''
  try {
    const detail = await getAiConversation(conversation.id, accessToken())
    messages.value = detail.messages
    activeConversationId.value = detail.id
    warning.value = ''
    historyOpen.value = false
    await hydrateFeedback(messages.value)
    scrollToBottom()
  } catch (cause) {
    historyError.value = cause instanceof Error ? cause.message : '加载会话失败'
  } finally {
    historyLoading.value = false
  }
}

/** 删除一条历史会话；当前会话被删除后立即回到新对话。 */
async function removeConversation(conversation: AiConversationSummary): Promise<void> {
  if (!window.confirm(`删除会话“${conversation.title}”？此操作不可恢复。`)) return
  historyLoading.value = true
  try {
    await deleteAiConversation(conversation.id, accessToken())
    if (activeConversationId.value === conversation.id) startNewConversation()
    await refreshConversations()
  } catch (cause) {
    historyError.value = cause instanceof Error ? cause.message : '删除会话失败'
  } finally {
    historyLoading.value = false
  }
}

/** 滚动到最新消息，避免工具结果被遮挡。 */
function scrollToBottom(): void {
  void nextTick(() => {
    messagesElement.value?.scrollTo({ top: messagesElement.value.scrollHeight })
  })
}

/** 工具完成后的一行中文摘要，失败时直接展示模型可读的错误。 */
function toolDetail(result: AiToolResultEvent): string {
  if (!result.ok) return result.error?.message || '执行失败'
  const data = result.data || {}
  if (result.name === 'get_inventory') return `已找到 ${Number(data.count ?? 0)} 条物料`
  if (result.name === 'list_suppliers') return `已找到 ${Number(data.count ?? 0)} 家供应商`
  if (result.name === 'list_materials') return `已找到 ${Number(data.count ?? 0)} 条物料`
  if (result.name === 'save_write_draft') {
    const draft = (data.question ? data : (data.data as Record<string, unknown> | undefined)) || {}
    return String(draft.question || '已保存创建草案，继续补充信息')
  }
  if (result.name === 'confirm_write_draft') return '已确认写入系统'
  if (result.name === 'cancel_write_draft') return '已取消创建草案'
  if (result.name === 'get_purchase_request_status') {
    return `当前状态：${String(data.status_label ?? '未知')}`
  }
  if (result.name === 'remember_user_memory') return '已保存到长期记忆'
  if (result.name === 'request_human_handoff') return '已转人工处理'
  if (result.confirmation) return '已生成草案，等待确认'
  return `已完成（${result.duration_ms} 毫秒）`
}

/** 金额统一展示两位小数。 */
function formatMoney(value: number): string {
  return `¥${Number(value || 0).toFixed(2)}`
}

/** 把后端结构化复核原因翻译成可读提示，未知原因也保留原文便于排障。 */
function handoffMessage(reasons?: string[]): string {
  const labels: Record<string, string> = {
    amount_threshold: '金额达到复核阈值',
    price_missing: '明细缺少预计单价',
    duplicate_material: '存在重复物料',
    many_items: '明细项目较多',
    large_quantity: '单条数量异常偏大'
  }
  const details = (reasons || []).map((reason) => labels[reason] || reason).join('、')
  return details
    ? `建议采购员复核后再确认创建：${details}。`
    : '建议采购员复核后再确认创建。'
}

/** 把记忆更新时间格式化为本地日期与时间。 */
function formatMemoryTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  }).format(date)
}

/** 转人工状态中文名，聊天卡片在后端未回传标签时使用。 */
function handoffStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    waiting_human: '等待人工',
    resumed: '正在恢复',
    closed: '已处理'
  }
  return labels[status] || status
}

/** 打开长期记忆弹窗并加载当前开关与列表。 */
function openMemoryDialog(): void {
  if (!accessToken()) {
    ElMessage.warning('请先登录后再管理长期记忆')
    return
  }
  memoryDialog.value.visible = true
  void loadMemories()
}

/** 并行读取开关与列表；失败只影响弹窗内容，不影响对话。 */
async function loadMemories(): Promise<void> {
  memoryLoading.value = true
  memoryDialog.value.error = ''
  try {
    const [settings, items] = await Promise.all([
      getAiMemorySettings(accessToken()),
      listAiMemories({}, accessToken())
    ])
    memoryDialog.value.enabled = settings.enabled
    memoryItems.value = items
  } catch (cause) {
    memoryDialog.value.error = cause instanceof Error ? cause.message : '加载长期记忆失败'
  } finally {
    memoryLoading.value = false
  }
}

/** 保存用户级开关；关闭只停止注入与自动写入，不删除已有记忆。 */
async function saveMemorySwitch(value: boolean | string | number): Promise<void> {
  const enabled = Boolean(value)
  if (memorySaving.value) return
  memorySaving.value = true
  memoryDialog.value.error = ''
  try {
    const settings = await saveAiMemorySettings(enabled, accessToken())
    memoryDialog.value.enabled = settings.enabled
    ElMessage.success(settings.enabled ? '已启用长期记忆' : '已关闭长期记忆，已有内容仍保留')
  } catch (cause) {
    // 保存失败时把开关拨回原状态，避免界面与服务端状态不一致。
    memoryDialog.value.enabled = !enabled
    memoryDialog.value.error = cause instanceof Error ? cause.message : '保存记忆开关失败'
  } finally {
    memorySaving.value = false
  }
}

/** 手动新增一条长期记忆，重复内容由后端合并为同一条。 */
async function submitMemory(): Promise<void> {
  const content = memoryDialog.value.content.trim()
  if (!content || memorySaving.value) return
  memorySaving.value = true
  memoryDialog.value.error = ''
  try {
    const item = await createAiMemory(
      { kind: memoryDialog.value.kind, content },
      accessToken()
    )
    memoryItems.value = [
      item,
      ...memoryItems.value.filter((existing) => existing.id !== item.id)
    ]
    memoryDialog.value.content = ''
    ElMessage.success('已添加长期记忆')
  } catch (cause) {
    memoryDialog.value.error = cause instanceof Error ? cause.message : '新增长期记忆失败'
  } finally {
    memorySaving.value = false
  }
}

/** 删除单条记忆，操作前二次确认避免误删。 */
async function removeMemory(item: AiMemory): Promise<void> {
  if (memorySaving.value) return
  if (!window.confirm(`删除这条长期记忆？\n${item.content}`)) return
  memorySaving.value = true
  memoryDialog.value.error = ''
  try {
    await deleteAiMemory(item.id, accessToken())
    memoryItems.value = memoryItems.value.filter((existing) => existing.id !== item.id)
    ElMessage.success('已删除该记忆')
  } catch (cause) {
    memoryDialog.value.error = cause instanceof Error ? cause.message : '删除长期记忆失败'
  } finally {
    memorySaving.value = false
  }
}

/** 按关键词清理匹配的记忆，保留其他内容。 */
async function clearMemoryByKeyword(): Promise<void> {
  const keyword = memoryDialog.value.keyword.trim()
  if (!keyword || memorySaving.value) return
  memorySaving.value = true
  memoryDialog.value.error = ''
  try {
    const deleted = await clearAiMemories({ keyword }, accessToken())
    memoryDialog.value.keyword = ''
    await loadMemories()
    ElMessage.success(`已清理 ${deleted} 条匹配记忆`)
  } catch (cause) {
    memoryDialog.value.error = cause instanceof Error ? cause.message : '清理长期记忆失败'
  } finally {
    memorySaving.value = false
  }
}

/** 清空当前账号全部记忆，操作不可恢复。 */
async function clearAllMemories(): Promise<void> {
  if (memorySaving.value || !memoryItems.value.length) return
  if (!window.confirm('清空全部长期记忆？该操作不可恢复。')) return
  memorySaving.value = true
  memoryDialog.value.error = ''
  try {
    const deleted = await clearAiMemories({}, accessToken())
    memoryItems.value = []
    ElMessage.success(`已清空 ${deleted} 条长期记忆`)
  } catch (cause) {
    memoryDialog.value.error = cause instanceof Error ? cause.message : '清空长期记忆失败'
  } finally {
    memorySaving.value = false
  }
}

/** 按错误责任方给出下一步动作：用户可改、上游可等、权限需换账号。 */
function errorActionLabel(owner?: AiMessage['errorOwner']): string {
  if (owner === 'user') return '修改问题后重试'
  if (owner === 'upstream') return '稍后再试'
  if (owner === 'agent') return '换个问法重试'
  return '重试'
}

/** 采购申请状态中文名，与后端一致。 */
function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    draft: '草稿',
    submitted: '待审批',
    approved: '已通过',
    rejected: '已驳回',
    ordered: '已下单',
    received: '已入库'
  }
  return labels[status] || status
}

/** 确保当前助手消息有稳定 ID，再执行反馈请求。 */
function messageForFeedback(index: number): AiMessage | undefined {
  const message = messages.value[index]
  if (!message) return undefined
  if (!message.id) message.id = localMessageId(index)
  return message
}

/** 点赞或在已点赞时撤销；点踩原因通过弹窗修改。 */
async function toggleLike(index: number): Promise<void> {
  const message = messageForFeedback(index)
  const token = accessToken()
  if (!message || !token || loading.value || feedbackLoading.value) return
  feedbackLoading.value = true
  try {
    if (message.feedback?.rating === 1) {
      await revokeAiFeedback(message.id as string, token)
      message.feedback = undefined
      ElMessage.success('已撤销反馈')
      return
    }
    message.feedback = await saveAiFeedback(
      {
        messageId: message.id as string,
        threadId: activeConversationId.value,
        runId: message.runId,
        rating: 1,
        reasons: [],
        comment: ''
      },
      token
    )
    ElMessage.success('感谢反馈')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '保存反馈失败')
  } finally {
    feedbackLoading.value = false
  }
}

/** 打开点踩弹窗；已有点踩时回填原因与说明以便修改。 */
function openDislikeDialog(index: number): void {
  const message = messages.value[index]
  if (!message || !accessToken() || loading.value) return
  feedbackDialog.value = {
    visible: true,
    messageIndex: index,
    reasons: message.feedback?.rating === -1 ? [...message.feedback.reasons] : [],
    comment: message.feedback?.rating === -1 ? message.feedback.comment : ''
  }
}

/** 保存点踩原因和可选说明，覆盖当前用户此前对该消息的反馈。 */
async function submitDislike(): Promise<void> {
  const message = messageForFeedback(feedbackDialog.value.messageIndex)
  const token = accessToken()
  if (!message || !token || feedbackLoading.value) return
  if (!feedbackDialog.value.reasons.length) {
    ElMessage.warning('请至少选择一个点踩原因')
    return
  }
  feedbackLoading.value = true
  try {
    message.feedback = await saveAiFeedback(
      {
        messageId: message.id as string,
        threadId: activeConversationId.value,
        runId: message.runId,
        rating: -1,
        reasons: [...feedbackDialog.value.reasons],
        comment: feedbackDialog.value.comment.trim()
      },
      token
    )
    feedbackDialog.value.visible = false
    ElMessage.success('反馈已保存')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '保存反馈失败')
  } finally {
    feedbackLoading.value = false
  }
}

/** 在弹窗中撤销当前消息的已有反馈，保留对话内容。 */
async function revokeFeedbackFromDialog(): Promise<void> {
  const message = messageForFeedback(feedbackDialog.value.messageIndex)
  const token = accessToken()
  if (!message || !token || !message.feedback || feedbackLoading.value) return
  feedbackLoading.value = true
  try {
    await revokeAiFeedback(message.id as string, token)
    message.feedback = undefined
    feedbackDialog.value.visible = false
    ElMessage.success('已撤销反馈')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '撤销反馈失败')
  } finally {
    feedbackLoading.value = false
  }
}

/**
 * 执行一轮流式对话，把同一助手消息的工具过程与最终文字聚合在一起。
 * @param index 当前助手消息在列表中的位置
 */
async function runTurn(index: number): Promise<void> {
  const message = messages.value[index]
  if (!message) return
  loading.value = true
  warning.value = ''
  controller = new AbortController()
  // 记录本轮选中的技能，发送期间选择器禁用，保证请求与回显一致。
  const activeSkillId = selectedSkillId.value || undefined
  const activeSkill = selectedSkill.value
  message.skill = activeSkill
    ? { id: activeSkill.id, name: activeSkill.name, version: activeSkill.version }
    : undefined
  // 只回传用户与助手的纯文本，工具过程和引用不进入下一轮模型上下文。
  const context = messages.value
    .slice(0, index)
    .filter((item) => item.content)
    .slice(-40)
  try {
    await streamAiChat(
      context,
      controller.signal,
      {
        onContent: (text) => {
          message.content += text
          scrollToBottom()
        },
        onThread: (id) => {
          activeConversationId.value = id
        },
        onRun: (runId) => {
          message.runId = runId
        },
        onMessage: (messageId) => {
          message.id = messageId
        },
        onSources: (sources) => {
          message.sources = sources
        },
        onWarning: (text) => {
          warning.value = text
          message.warning = text
        },
        onMemory: (summary) => {
          // 只记录命中条数，用于轻量提示，不在前端展开记忆原文。
          message.memoryCount = summary.used ? summary.count : undefined
        },
        onHandoff: (handoff) => {
          message.handoff = handoff
          scrollToBottom()
        },
        onSkill: (skill) => {
          message.skill = skill
        },
        onToolCall: (call) => {
          message.tools ??= []
          message.tools.push({
            id: call.id,
            name: call.name,
            label: call.display,
            status: 'running',
            detail: `${call.display}…`
          })
          scrollToBottom()
        },
        onToolResult: (result) => {
          const tool = message.tools?.find((item) => item.id === result.id)
          if (tool) {
            tool.status = result.ok ? (result.confirmation ? 'pending' : 'done') : 'error'
            tool.detail = toolDetail(result)
            tool.receipt = result.receipt ?? null
            // 回执时间直接附在过程说明后，用户不展开也能看到数据是什么时候查的。
            if (result.receipt?.observed_at) {
              const observed = new Date(result.receipt.observed_at)
              tool.detail += ` · ${observed.toLocaleTimeString('zh-CN', { hour12: false })}`
            }
          }
          if (result.confirmation) message.confirmation = result.confirmation
          scrollToBottom()
        }
      },
      accessToken(),
      activeConversationId.value || undefined,
      activeSkillId
    )
  } catch (cause) {
    if (!controller.signal.aborted) {
      message.error = cause instanceof Error ? cause.message : 'AI 请求失败，请稍后重试'
      message.errorOwner = (cause as (Error & { owner?: AiMessage['errorOwner'] }) | null)?.owner
    }
  } finally {
    loading.value = false
    controller = null
    void refreshConversations()
  }
}

/** 发送新问题，保留此前全部对话。 */
async function send(): Promise<void> {
  const question = input.value.trim()
  if (!question || loading.value) return
  // 仍有待确认卡片时开启新检查点线程，避免把新问题恢复成旧中断。
  messages.value.push({ role: 'user', content: question })
  const index = messages.value.length
  messages.value.push({ role: 'assistant', content: '', id: localMessageId(index) })
  input.value = ''
  scrollToBottom()
  await runTurn(index)
}

/** 失败后重试最近一轮，不新增重复的用户气泡。 */
async function retry(index: number): Promise<void> {
  const message = messages.value[index]
  if (!message || loading.value) return
  // 重试按新一轮执行，避免复用已经失败或暂停的检查点。
  message.content = ''
  message.tools = []
  message.sources = undefined
  message.warning = undefined
  message.error = ''
  message.confirmError = ''
  message.confirmation = undefined
  message.feedback = undefined
  message.handoff = undefined
  message.memoryCount = undefined
  await runTurn(index)
}

/** 确认写操作草案；token 一次性，成功后卡片替换为业务回执。 */
async function confirmDraft(index: number): Promise<void> {
  const message = messages.value[index]
  const confirmation = message?.confirmation
  if (!message || !confirmation || confirming.value || loading.value) return
  // 审批与创建共用确认结果结构，动作名称只在确认前从草案读取。
  const actionLabel =
    confirmation.draft.action_label ||
    (confirmation.draft.action === 'reject'
      ? '采购申请驳回'
      : confirmation.draft.action === 'approve'
        ? '采购申请审批'
        : '采购申请创建')
  confirming.value = true
  message.confirmError = ''
  try {
    const request = await confirmAiDraft(confirmation.token, accessToken())
    message.confirmation = undefined
    message.confirmedRequest = request
    message.confirmedLabel = actionLabel
    messages.value.push({
      id: localMessageId(messages.value.length),
      role: 'assistant',
      content: `已完成${actionLabel} ${request.requestNo}，当前状态：${statusLabel(request.status)}。`,
      runId: message.runId
    })
    scrollToBottom()
  } catch (cause) {
    message.confirmError = cause instanceof Error ? cause.message : '确认创建失败，请重试'
  } finally {
    confirming.value = false
  }
}

/** 取消本次写入，卡片消失但对话历史保留。 */
function cancelConfirmation(index: number): void {
  const message = messages.value[index]
  if (!message) return
  const token = message.confirmation?.token
  message.confirmation = undefined
  message.confirmError = ''
  // 取消请求失败不阻断本地交互，token 仍会在 TTL 后自然过期。
  if (token) void cancelAiDraft(token, accessToken()).catch(() => undefined)
  messages.value.push({
    id: localMessageId(messages.value.length),
    role: 'assistant',
    content: '已取消本次操作，草案不会写入系统。',
    runId: message.runId
  })
  scrollToBottom()
}

onMounted(() => {
  document.addEventListener('fullscreenchange', syncFullscreenState)
  document.addEventListener('keydown', handleFullscreenKeydown)
  // 独立页初始即为打开状态，挂载后主动恢复当前账号最近一次会话。
  if (standalone.value && !historyInitialized) {
    historyInitialized = true
    void refreshConversations(true)
    void refreshSkills()
  }
})

onBeforeUnmount(() => {
  document.removeEventListener('fullscreenchange', syncFullscreenState)
  document.removeEventListener('keydown', handleFullscreenKeydown)
  if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined)
  stop()
  document.body.classList.remove('ai-panel-open')
  document.body.style.top = ''
  if (lockedScrollY) {
    window.scrollTo(0, lockedScrollY)
    lockedScrollY = 0
  }
})
</script>

<style scoped>
.ai-launcher { position: fixed; right: 24px; bottom: max(24px, env(safe-area-inset-bottom)); z-index: 1900; display: grid; width: 58px; height: 58px; place-items: center; padding: 0; border: 1px solid color-mix(in srgb, var(--ps-mint-strong) 28%, var(--ps-line)); border-radius: 18px; background: var(--ps-surface); color: var(--ps-mint-strong); box-shadow: 0 18px 38px -18px rgba(6, 23, 38, .48), inset 0 1px 0 color-mix(in srgb, var(--ps-surface) 75%, transparent); cursor: pointer; transition: transform .18s ease, box-shadow .18s ease, border-color .18s ease; }
.ai-launcher::before { content: ''; position: absolute; inset: 5px; border-radius: 14px; background: color-mix(in srgb, var(--ps-mint-soft) 72%, transparent); opacity: .72; }
.ai-launcher::after { content: ''; position: absolute; right: 4px; bottom: 4px; width: 9px; height: 9px; border: 2px solid var(--ps-surface); border-radius: 50%; background: var(--ps-mint-strong); }
.ai-launcher svg { position: relative; z-index: 1; width: 34px; height: 34px; overflow: visible; }
.ai-launcher__bubble { fill: url(#ai-launcher-bubble); }
.ai-launcher__line { fill: none; stroke: #f6fffc; stroke-width: 1.8; stroke-linecap: round; }
.ai-launcher__spark { fill: var(--ps-amber); }
.ai-launcher__node { fill: var(--ps-surface); stroke: var(--ps-mint-strong); stroke-width: 1.2; }
  .ai-launcher:hover { transform: scale(1.02); border-color: var(--ps-mint-strong); box-shadow: 0 22px 46px -18px rgba(6, 23, 38, .56), 0 0 0 5px color-mix(in srgb, var(--ps-mint-strong) 12%, transparent); }
  .ai-launcher:active { transform: scale(.98); }
.ai-panel { position: fixed; right: 24px; bottom: 24px; z-index: 1900; display: flex; flex-direction: column; width: min(430px, calc(100vw - 32px)); height: min(650px, calc(100dvh - 48px)); background: var(--ps-surface); color: var(--ps-text); border: 1px solid var(--ps-line); border-radius: 18px; box-shadow: var(--ps-shadow-lg); overflow: hidden; }
.ai-panel.is-standalone { position: relative; inset: auto; width: 100%; height: 100%; min-height: 0; border-radius: 22px; box-shadow: 0 24px 70px -38px rgba(8, 28, 44, .55); }
.ai-panel.is-standalone .ai-header { padding: 15px 20px; }
.ai-panel.is-standalone .ai-messages { padding: 20px max(20px, calc((100% - 920px) / 2)); }
.ai-panel.is-standalone .ai-form { padding-right: max(20px, calc((100% - 920px) / 2)); padding-left: max(20px, calc((100% - 920px) / 2)); }
.ai-panel.is-standalone .ai-message { max-width: 920px; margin-right: auto; margin-left: auto; }
.ai-panel:fullscreen, .ai-panel.is-fullscreen { top: 0; right: 0; bottom: 0; left: 0; width: 100vw; height: 100dvh; border: 0; border-radius: 0; box-shadow: none; }
.ai-header { display: flex; align-items: center; justify-content: space-between; padding: 14px 16px; border-bottom: 1px solid var(--ps-line); background: var(--ps-surface-soft); color: var(--ps-ink); }
.ai-header > div:first-child { min-width: 0; }
.ai-header strong { font-size: 15px; letter-spacing: .02em; }
.ai-header-title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.ai-skill-badge { display: inline-flex; max-width: 220px; align-items: center; padding: 2px 7px; border: 1px solid color-mix(in srgb, var(--ps-mint-strong) 26%, var(--ps-line)); border-radius: 999px; background: var(--ps-mint-soft); color: var(--ps-mint-strong); font-size: 10px; font-weight: 600; line-height: 1.4; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ai-header small { display: block; margin-top: 4px; color: var(--ps-muted); font-size: 11px; }
.ai-header-actions { display: flex; flex: none; align-items: center; gap: 5px; }
.ai-header button { width: 32px; height: 32px; border: 1px solid transparent; border-radius: 8px; background: transparent; color: var(--ps-muted); font-size: 22px; line-height: 1; cursor: pointer; transition: background-color .18s ease, color .18s ease, border-color .18s ease; }
.ai-header button:hover { border-color: var(--ps-line); background: var(--ps-mint-soft); color: var(--ps-mint-strong); }
.ai-header button:disabled { opacity: .45; cursor: not-allowed; }
.ai-header button:focus-visible { outline: 2px solid var(--ps-mint-strong); outline-offset: 2px; }
.ai-header-icon svg { width: 18px; height: 18px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.ai-history { position: absolute; z-index: 3; top: 68px; right: 12px; left: 12px; max-height: min(420px, calc(100% - 150px)); padding: 12px; overflow-y: auto; border: 1px solid var(--ps-line); border-radius: 13px; background: var(--ps-surface); box-shadow: var(--ps-shadow-md); }
.ai-history-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.ai-history-head strong { color: var(--ps-ink); font-size: 13px; }
.ai-history-head button { width: 26px; height: 26px; border: 0; border-radius: 7px; background: var(--ps-surface-muted); color: var(--ps-muted); font-size: 18px; line-height: 1; cursor: pointer; }
.ai-history-list { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }
.ai-history-list li { display: flex; align-items: stretch; border: 1px solid var(--ps-line); border-radius: 9px; background: var(--ps-surface-soft); overflow: hidden; }
.ai-history-list li.active { border-color: var(--ps-mint-strong); background: var(--ps-mint-soft); }
.ai-history-entry { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 4px; padding: 9px 10px; border: 0; background: transparent; color: var(--ps-text); text-align: left; cursor: pointer; }
.ai-history-entry strong { overflow: hidden; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.ai-history-entry small { color: var(--ps-muted); font-size: 10px; }
.ai-history-delete { width: 34px; flex: none; border: 0; border-left: 1px solid var(--ps-line-soft); background: transparent; color: var(--ps-subtle); font-size: 18px; cursor: pointer; }
.ai-history-delete:hover { background: #fff1f0; color: #b42318; }
.ai-history-empty { margin: 10px 0 4px; color: var(--ps-muted); font-size: 12px; text-align: center; }
.ai-messages { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: 16px; background: linear-gradient(180deg, var(--ps-surface-soft), var(--ps-surface) 220px); }
.ai-panel.is-fullscreen .ai-messages, .ai-panel:fullscreen .ai-messages { padding-right: max(20px, calc((100vw - 1120px) / 2)); padding-left: max(20px, calc((100vw - 1120px) / 2)); }
.ai-message { margin-bottom: 12px; padding: 11px 12px; background: var(--ps-surface-muted); border: 1px solid var(--ps-line-soft); border-radius: 11px; overflow-wrap: anywhere; }
.ai-message.user { background: var(--ps-mint-soft); border-color: color-mix(in srgb, var(--ps-mint-strong) 26%, var(--ps-line)); }
.ai-message strong { font-size: 12px; color: var(--ps-muted); }
.ai-message-head { display: flex; align-items: center; gap: 7px; }
.ai-message-skill { color: var(--ps-mint-strong); font-size: 10px; }
.ai-message p { margin: 6px 0 0; white-space: pre-wrap; font-size: 14px; line-height: 1.6; }
.ai-thinking { color: var(--ps-muted); }
.ai-markdown { margin-top: 6px; font-size: 14px; line-height: 1.65; overflow-wrap: anywhere; }
.ai-markdown :deep(p) { margin: 6px 0 0; white-space: pre-wrap; }
.ai-markdown :deep(h3), .ai-markdown :deep(h4), .ai-markdown :deep(h5), .ai-markdown :deep(h6) { margin: 10px 0 0; font-size: 14px; line-height: 1.5; }
.ai-markdown :deep(ul), .ai-markdown :deep(ol) { margin: 6px 0 0; padding-left: 20px; }
.ai-markdown :deep(li) { margin: 2px 0; }
.ai-markdown :deep(code) { padding: 1px 4px; border-radius: 4px; background: var(--ps-surface-soft); font-size: 12px; }
.ai-markdown :deep(pre) { margin: 8px 0 0; padding: 8px; overflow-x: auto; border-radius: 8px; background: #101828; color: #f2f4f7; }
.ai-markdown :deep(pre code) { padding: 0; background: none; color: inherit; }
.ai-markdown :deep(blockquote) { margin: 8px 0 0; padding: 4px 10px; border-left: 3px solid var(--ps-line); color: var(--ps-muted); }
.ai-markdown :deep(hr) { margin: 10px 0 0; border: 0; border-top: 1px solid var(--ps-line); }
.ai-markdown :deep(a) { color: var(--el-color-primary); text-decoration: underline; text-underline-offset: 2px; }
.ai-markdown :deep(.ai-table-wrap) { margin: 8px auto 0; max-width: 100%; overflow-x: auto; }
.ai-markdown :deep(table) { width: max-content; min-width: 100%; margin-inline: auto; border-collapse: collapse; font-size: 12px; }
.ai-markdown :deep(th), .ai-markdown :deep(td) { padding: 4px 8px; border: 1px solid var(--ps-line); text-align: center; vertical-align: middle; white-space: nowrap; }
.ai-markdown :deep(th) { background: var(--ps-surface-soft); font-weight: 600; }
.ai-markdown :deep(tbody tr:nth-child(even)) { background: var(--ps-surface-soft); }
.ai-markdown :deep(.is-center) { text-align: center; }
.ai-markdown :deep(.is-right) { text-align: right; }
.ai-tools { margin: 8px 0 0; padding: 9px 11px; list-style: none; border-radius: 9px; background: var(--ps-surface-soft); border: 1px solid var(--ps-line-soft); }
.ai-tool { display: flex; align-items: center; gap: 7px; padding: 3px 0; font-size: 12px; color: var(--ps-text); }
.ai-tool small { margin-left: auto; color: var(--ps-muted); text-align: right; }
.ai-tool-dot { width: 7px; height: 7px; flex: none; border-radius: 50%; background: #98a2b3; }
.ai-tool.running .ai-tool-dot { background: #2455a5; animation: ai-pulse 1s infinite alternate; }
.ai-tool.done .ai-tool-dot { background: #2f9e7f; }
.ai-tool.pending .ai-tool-dot { background: #f79009; }
.ai-tool.error .ai-tool-dot { background: #f04438; }
@keyframes ai-pulse { from { opacity: .35; } to { opacity: 1; } }
.ai-confirm { margin-top: 10px; padding: 10px; border: 1px solid #fec84b; border-radius: 10px; background: #fffaeb; }
.ai-confirm-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ai-confirm-head small { color: #b54708; font-size: 11px; }
.ai-confirm-title { font-weight: 600; }
.ai-confirm-reason { color: #667085; font-size: 12px; }
.ai-confirm table { width: 100%; margin: 8px auto 0; border-collapse: collapse; font-size: 12px; }
.ai-confirm th, .ai-confirm td { padding: 3px 4px; border-bottom: 1px solid #f2e6c9; text-align: center; vertical-align: middle; }
.ai-confirm th { color: #667085; font-weight: 500; }
.ai-confirm-total { color: #b54708; font-weight: 600; }
.ai-confirm-supplier { color: #667085; font-size: 12px; }
.ai-confirm-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
  .ai-confirm-actions button { min-height: 34px; padding: 7px 13px; border: 1px solid var(--ps-button-border); border-radius: 8px; background: var(--ps-button-surface); color: var(--ps-button-text); cursor: pointer; transition: background-color .18s ease, border-color .18s ease, color .18s ease; }
  .ai-confirm-actions button:hover { border-color: var(--ps-button-border-hover); background: var(--ps-button-surface-hover); color: var(--ps-button-text-hover); }
  .ai-confirm-actions button:last-child { border-color: var(--ps-button-primary); background: var(--ps-button-primary); color: var(--ps-button-primary-text); }
  .ai-confirm-actions button:last-child:hover { border-color: var(--ps-button-primary-hover); background: var(--ps-button-primary-hover); color: var(--ps-button-primary-text); }
.ai-confirm-actions button:disabled { opacity: .5; cursor: not-allowed; }
.ai-sources { margin: 10px 0 0; padding: 8px 10px; list-style: none; border-top: 1px dashed var(--ps-line); font-size: 12px; color: var(--ps-muted); }
.ai-sources li { display: flex; gap: 6px; justify-content: space-between; padding: 3px 0; }
.ai-sources span { flex: none; color: var(--el-color-primary); font-weight: 600; }
.ai-feedback { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 10px; padding-top: 9px; border-top: 1px dashed var(--ps-line); }
.ai-feedback button { min-height: 28px; padding: 4px 9px; border: 1px solid var(--ps-line); border-radius: 8px; background: var(--ps-surface); color: var(--ps-muted); font-size: 12px; cursor: pointer; transition: border-color .18s ease, color .18s ease, background-color .18s ease; }
.ai-feedback button:hover { border-color: var(--ps-mint-strong); color: var(--ps-mint-strong); }
.ai-feedback button.active { border-color: color-mix(in srgb, var(--ps-mint-strong) 45%, var(--ps-line)); background: var(--ps-mint-soft); color: var(--ps-mint-strong); font-weight: 600; }
.ai-feedback button:disabled { opacity: .5; cursor: not-allowed; }
.ai-feedback small { color: var(--ps-muted); font-size: 11px; }
.ai-memory-note { display: block; margin-top: 6px; color: var(--ps-muted); font-size: 11px; }
.ai-handoff-card { margin-top: 10px; padding: 10px 12px; border: 1px solid color-mix(in srgb, var(--ps-mint-strong) 38%, var(--ps-line)); border-radius: 10px; background: var(--ps-mint-soft); }
.ai-handoff-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ai-handoff-head small { color: var(--ps-mint-strong); font-size: 11px; }
.ai-handoff-meta { margin: 6px 0 0; color: var(--ps-text); font-size: 12px; }
.ai-handoff-summary { margin: 6px 0; color: var(--ps-muted); font-size: 12px; line-height: 1.6; }
.ai-handoff-card > small { color: var(--ps-muted); font-size: 11px; }
.ai-memory-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; margin-bottom: 12px; }
.ai-memory-head strong { display: block; color: var(--ps-ink); font-size: 14px; }
.ai-memory-head small { display: block; margin-top: 3px; color: var(--ps-muted); font-size: 12px; line-height: 1.5; }
.ai-memory-form { display: grid; grid-template-columns: 128px 1fr auto; align-items: start; gap: 8px; }
.ai-memory-tools { display: flex; align-items: center; gap: 8px; margin: 10px 0 12px; }
.ai-memory-tools :deep(.el-input) { flex: 1; }
.ai-memory-empty { margin: 8px 0; color: var(--ps-muted); font-size: 13px; }
.ai-memory-list { max-height: 280px; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
.ai-memory-list li { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; padding: 9px 2px; border-top: 1px dashed var(--ps-line); }
.ai-memory-list li:first-child { border-top: 0; }
.ai-memory-kind { display: inline-block; padding: 1px 7px; border-radius: 999px; background: var(--ps-mint-soft); color: var(--ps-mint-strong); font-size: 11px; font-weight: 600; }
.ai-memory-list p { margin: 5px 0 3px; color: var(--ps-text); font-size: 13px; line-height: 1.55; word-break: break-word; }
.ai-memory-list small { color: var(--ps-muted); font-size: 11px; }
.ai-memory-remove { flex: none; width: 26px; height: 26px; padding: 0; border: 1px solid var(--ps-line); border-radius: 8px; background: transparent; color: var(--ps-muted); font-size: 16px; line-height: 1; cursor: pointer; }
.ai-memory-remove:hover { border-color: var(--el-color-danger); color: var(--el-color-danger); }
.ai-feedback-dialog__hint { margin: 0 0 12px; color: var(--ps-muted); font-size: 13px; }
.ai-feedback-dialog__reasons { display: flex; flex-wrap: wrap; gap: 4px 16px; margin-bottom: 14px; }
.ai-hint { color: var(--ps-muted); font-size: 14px; }
.ai-error { color: var(--el-color-danger); font-size: 13px; }
.ai-warning { color: var(--el-color-warning); font-size: 13px; }
.ai-success { color: var(--el-color-success); font-size: 13px; }
.ai-link { border: 0; background: none; color: var(--el-color-primary); font-size: 12px; cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
.ai-form { padding: 13px 16px 15px; border-top: 1px solid var(--ps-line); background: var(--ps-surface); }
.ai-skill-picker { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 9px; margin-bottom: 9px; }
.ai-form .ai-skill-picker > label { display: inline-flex; flex: none; margin: 0; color: var(--ps-muted); font-size: 11px; }
.ai-skill-select { width: 190px; }
.ai-skill-desc { flex: 1; min-width: 120px; color: var(--ps-muted); font-size: 11px; line-height: 1.45; }
.ai-panel.is-fullscreen .ai-form, .ai-panel:fullscreen .ai-form { padding-right: max(20px, calc((100vw - 1120px) / 2)); padding-left: max(20px, calc((100vw - 1120px) / 2)); }
.ai-form label { display: block; margin-bottom: 6px; font-size: 12px; }
.ai-form textarea { box-sizing: border-box; width: 100%; resize: none; padding: 10px 12px; border: 1px solid var(--ps-line); border-radius: 9px; background: var(--ps-input); color: var(--ps-text); font: inherit; transition: box-shadow .18s ease, background-color .18s ease; }
.ai-form textarea:focus { outline: none; background: var(--ps-surface); border-color: var(--el-color-primary); box-shadow: var(--ps-ring); }
.ai-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
  .ai-actions button { min-height: 36px; padding: 8px 16px; border: 1px solid var(--ps-button-primary); border-radius: 8px; background: var(--ps-button-primary); color: var(--ps-button-primary-text); font-weight: 600; cursor: pointer; transition: background-color .18s ease, border-color .18s ease, color .18s ease, box-shadow .18s ease, transform .18s ease; }
  .ai-actions button[type="button"] { border-color: var(--ps-button-border); background: var(--ps-button-surface); color: var(--ps-button-text); }
  .ai-actions button:not(:disabled):hover { border-color: var(--ps-button-primary-hover); background: var(--ps-button-primary-hover); color: var(--ps-button-primary-text); box-shadow: 0 8px 18px -10px var(--ps-button-primary-shadow); }
  .ai-actions button[type="button"]:not(:disabled):hover { border-color: var(--ps-button-border-hover); background: var(--ps-button-surface-hover); color: var(--ps-button-text-hover); box-shadow: 0 8px 18px -10px var(--ps-button-default-shadow); }
  .ai-actions button:not(:disabled):active { transform: translateY(1px); box-shadow: none; }
.ai-actions button:disabled { opacity: .5; cursor: not-allowed; }
:global(html[data-theme='dark'] .ai-confirm) { border-color: #6c5725; background: #2b2417; }
:global(html[data-theme='dark'] .ai-confirm th),
:global(html[data-theme='dark'] .ai-confirm td) { border-bottom-color: #483c24; }
:global(html[data-theme='dark'] .ai-confirm-head small),
:global(html[data-theme='dark'] .ai-confirm-total) { color: #eebf68; }
@media (max-width: 560px) { .ai-memory-form { grid-template-columns: 1fr; } }
@media (max-width: 480px) { .ai-panel { right: 12px; bottom: 12px; width: calc(100vw - 24px); height: min(640px, calc(100dvh - 24px)); } .ai-panel.is-standalone { right: auto; bottom: auto; width: 100%; height: 100%; border-radius: 16px; } .ai-panel.is-standalone .ai-messages, .ai-panel.is-standalone .ai-form { padding-right: 12px; padding-left: 12px; } .ai-launcher { right: 16px; bottom: max(16px, env(safe-area-inset-bottom)); width: 54px; height: 54px; border-radius: 17px; } }
</style>
