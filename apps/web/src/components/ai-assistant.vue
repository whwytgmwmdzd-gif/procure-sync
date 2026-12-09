<template>
  <Teleport to="body">
    <button v-if="!opened" class="ai-launcher" type="button" @click="opened = true">
      AI 助手
    </button>
    <section v-else class="ai-panel" role="dialog" aria-label="AI 助手" aria-modal="false">
      <header class="ai-header">
        <div><strong>AI 助手</strong><small>工具调用 · 知识库引用 · 写操作需确认</small></div>
        <button type="button" aria-label="关闭 AI 助手" @click="close">×</button>
      </header>
      <div ref="messagesElement" class="ai-messages" aria-live="polite">
        <p v-if="!messages.length" class="ai-hint">
          可以问库存、供应商或申请状态。涉及创建采购申请时，助手会先生成草案，确认后才写入系统。
        </p>
        <article v-for="(message, index) in messages" :key="index" :class="['ai-message', message.role]">
          <strong>{{ message.role === 'user' ? '你' : 'AI 助手' }}</strong>
          <ol v-if="message.tools?.length" class="ai-tools">
            <li v-for="tool in message.tools" :key="tool.id" :class="['ai-tool', tool.status]">
              <span class="ai-tool-dot" aria-hidden="true" />
              <span>{{ tool.label }}</span>
              <small>{{ tool.detail }}</small>
            </li>
          </ol>
          <p v-if="message.content">{{ message.content }}</p>
          <p v-else-if="message.role === 'assistant' && loading && !message.confirmation" class="ai-thinking">
            正在处理…
          </p>

          <div v-if="message.confirmation" class="ai-confirm">
            <div class="ai-confirm-head">
              <strong>待确认创建</strong>
              <small>确认前不会写入系统</small>
            </div>
            <p class="ai-confirm-title">{{ message.confirmation.draft.title }}</p>
            <p class="ai-confirm-reason">{{ message.confirmation.draft.reason }}</p>
            <table>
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
            <p class="ai-confirm-total">预计合计：{{ formatMoney(message.confirmation.draft.total_amount) }}</p>
            <p v-if="message.confirmation.draft.supplier_name" class="ai-confirm-supplier">
              意向供应商：{{ message.confirmation.draft.supplier_name }}
            </p>
            <div class="ai-confirm-actions">
              <button type="button" @click="cancelConfirmation(index)">取消</button>
              <button type="button" :disabled="confirming || loading" @click="confirmDraft(index)">确认创建</button>
            </div>
            <p v-if="message.confirmError" class="ai-error" role="alert">
              {{ message.confirmError }}
              <button type="button" class="ai-link" @click="retry(index)">重新生成草案</button>
            </p>
          </div>
          <p v-if="message.confirmedRequest" class="ai-success">
            已创建采购申请 {{ message.confirmedRequest.requestNo }}（{{ statusLabel(message.confirmedRequest.status) }}）。
          </p>
          <p v-if="message.error" class="ai-error" role="alert">
            {{ message.error }}
            <button type="button" class="ai-link" @click="retry(index)">重试</button>
          </p>
          <ul v-if="message.content && message.sources?.length" class="ai-sources">
            <li v-for="(source, sourceIndex) in message.sources" :key="`${source.filename}-${source.chunkIndex}`">
              引用 [{{ sourceIndex + 1 }}] · {{ source.filename }}（片段 {{ source.chunkIndex + 1 }}）
              <span>{{ Math.round(source.similarity * 100) }}%</span>
            </li>
          </ul>
        </article>
        <p v-if="warning" class="ai-warning" role="status">{{ warning }}</p>
      </div>
      <form class="ai-form" @submit.prevent="send">
        <label for="ai-question">你的问题</label>
        <textarea id="ai-question" v-model="input" placeholder="例如：抗磨液压油库存还剩多少，不够的话帮我建一条采购申请"
          :disabled="loading" maxlength="4000" rows="3" />
        <div class="ai-actions">
          <button v-if="loading" type="button" @click="stop">停止生成</button>
          <button type="submit" :disabled="loading || !input.trim()">发送</button>
        </div>
      </form>
    </section>
  </Teleport>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref } from 'vue'

import {
  cancelAiDraft,
  confirmAiDraft,
  streamAiChat,
  type AiMessage,
  type AiToolResultEvent
} from '@/api/ai'
import { useUserStore } from '@/stores/user'

/** 浮层开关，首页与后台共用单个实例。 */
const opened = ref(false)
/** 当前输入仅保存在内存，不写浏览器存储。 */
const input = ref('')
/** 历史消息随退出登录卸载而清除，避免跨账号残留。 */
const messages = ref<AiMessage[]>([])
/** 生成期间禁止重复发送以保持消息顺序。 */
const loading = ref(false)
/** 确认创建期间禁用重复点击，避免重复提交。 */
const confirming = ref(false)
/** 知识库不可用等非致命提示，不阻断对话。 */
const warning = ref('')
/** 流式追加后保持视口跟随最新消息。 */
const messagesElement = ref<HTMLElement | null>(null)
/** 当前登录态，工具调用需要把令牌转发给 AI 服务。 */
const userStore = useUserStore()
/** 取消控制器同时中止浏览器读取与服务端上游调用。 */
let controller: AbortController | null = null
/** 当前会话的检查点线程，服务端首次响应后保存。 */
let threadId = ''

/** 停止当前生成，保留已经收到的文字。 */
function stop(): void {
  controller?.abort()
}

/** 关闭时释放正在进行的连接。 */
function close(): void {
  stop()
  opened.value = false
}

/** 当前登录令牌，未登录时不带 Authorization。 */
function accessToken(): string | undefined {
  return userStore.token || undefined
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
  if (result.name === 'get_purchase_request_status') {
    return `当前状态：${String(data.status_label ?? '未知')}`
  }
  if (result.confirmation) return '已生成草案，等待确认'
  return `已完成（${result.duration_ms} 毫秒）`
}

/** 金额统一展示两位小数。 */
function formatMoney(value: number): string {
  return `¥${Number(value || 0).toFixed(2)}`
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
          threadId = id
        },
        onSources: (sources) => {
          message.sources = sources
        },
        onWarning: (text) => {
          warning.value = text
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
          }
          if (result.confirmation) message.confirmation = result.confirmation
          scrollToBottom()
        }
      },
      accessToken(),
      threadId
    )
  } catch (cause) {
    if (!controller.signal.aborted) {
      message.error = cause instanceof Error ? cause.message : 'AI 请求失败，请稍后重试'
    }
  } finally {
    loading.value = false
    controller = null
  }
}

/** 发送新问题，保留此前全部对话。 */
async function send(): Promise<void> {
  const question = input.value.trim()
  if (!question || loading.value) return
  // 仍有待确认卡片时开启新检查点线程，避免把新问题恢复成旧中断。
  if (messages.value.some((item) => item.confirmation)) threadId = ''
  messages.value.push({ role: 'user', content: question })
  const index = messages.value.length
  messages.value.push({ role: 'assistant', content: '' })
  input.value = ''
  scrollToBottom()
  await runTurn(index)
}

/** 失败后重试最近一轮，不新增重复的用户气泡。 */
async function retry(index: number): Promise<void> {
  const message = messages.value[index]
  if (!message || loading.value) return
  // 重试按新一轮执行，避免复用已经失败或暂停的检查点。
  threadId = ''
  message.content = ''
  message.tools = []
  message.sources = undefined
  message.error = ''
  message.confirmError = ''
  message.confirmation = undefined
  await runTurn(index)
}

/** 确认创建草案；token 一次性，成功后卡片替换为创建结果。 */
async function confirmDraft(index: number): Promise<void> {
  const message = messages.value[index]
  const confirmation = message?.confirmation
  if (!message || !confirmation || confirming.value || loading.value) return
  confirming.value = true
  message.confirmError = ''
  try {
    const request = await confirmAiDraft(confirmation.token, accessToken())
    message.confirmation = undefined
    message.confirmedRequest = request
    messages.value.push({
      role: 'assistant',
      content: `已创建采购申请 ${request.requestNo}，当前状态：${statusLabel(request.status)}。`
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
  messages.value.push({ role: 'assistant', content: '已取消本次创建，草案不会写入系统。' })
  scrollToBottom()
}

onBeforeUnmount(stop)
</script>

<style scoped>
.ai-launcher { position: fixed; right: 24px; bottom: 24px; z-index: 2100; padding: 13px 20px; border: 0; border-radius: 24px; background: #175cd3; color: white; box-shadow: 0 6px 22px #175cd344; cursor: pointer; }
.ai-panel { position: fixed; right: 24px; bottom: 24px; z-index: 2100; display: flex; flex-direction: column; width: min(420px, calc(100vw - 32px)); height: min(640px, calc(100dvh - 48px)); background: #fff; color: #182230; border: 1px solid #dce4ef; border-radius: 16px; box-shadow: 0 12px 48px #18223030; overflow: hidden; }
.ai-header { display: flex; align-items: center; justify-content: space-between; padding: 16px; border-bottom: 1px solid #e4e7ec; }
.ai-header small { display: block; margin-top: 5px; color: #667085; font-size: 12px; }
.ai-header button { border: 0; background: none; font-size: 26px; cursor: pointer; }
.ai-messages { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; }
.ai-message { margin-bottom: 14px; padding: 12px; background: #f2f4f7; border-radius: 10px; overflow-wrap: anywhere; }
.ai-message.user { background: #eff6ff; }
.ai-message strong { font-size: 12px; color: #475467; }
.ai-message p { margin: 6px 0 0; white-space: pre-wrap; font-size: 14px; line-height: 1.6; }
.ai-thinking { color: #667085; }
.ai-tools { margin: 8px 0 0; padding: 8px 10px; list-style: none; border-radius: 8px; background: #f8fafc; border: 1px solid #e4e7ec; }
.ai-tool { display: flex; align-items: center; gap: 7px; padding: 3px 0; font-size: 12px; color: #344054; }
.ai-tool small { margin-left: auto; color: #667085; text-align: right; }
.ai-tool-dot { width: 7px; height: 7px; flex: none; border-radius: 50%; background: #98a2b3; }
.ai-tool.running .ai-tool-dot { background: #175cd3; animation: ai-pulse 1s infinite alternate; }
.ai-tool.done .ai-tool-dot { background: #12b76a; }
.ai-tool.pending .ai-tool-dot { background: #f79009; }
.ai-tool.error .ai-tool-dot { background: #f04438; }
@keyframes ai-pulse { from { opacity: .35; } to { opacity: 1; } }
.ai-confirm { margin-top: 10px; padding: 10px; border: 1px solid #fec84b; border-radius: 10px; background: #fffaeb; }
.ai-confirm-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ai-confirm-head small { color: #b54708; font-size: 11px; }
.ai-confirm-title { font-weight: 600; }
.ai-confirm-reason { color: #667085; font-size: 12px; }
.ai-confirm table { width: 100%; margin-top: 8px; border-collapse: collapse; font-size: 12px; }
.ai-confirm th, .ai-confirm td { padding: 3px 4px; border-bottom: 1px solid #f2e6c9; text-align: left; vertical-align: top; }
.ai-confirm th { color: #667085; font-weight: 500; }
.ai-confirm-total { color: #b54708; font-weight: 600; }
.ai-confirm-supplier { color: #667085; font-size: 12px; }
.ai-confirm-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
.ai-confirm-actions button { padding: 6px 12px; border: 1px solid #d0d5dd; border-radius: 6px; background: #fff; cursor: pointer; }
.ai-confirm-actions button:last-child { border-color: #175cd3; background: #175cd3; color: #fff; }
.ai-confirm-actions button:disabled { opacity: .5; cursor: not-allowed; }
.ai-sources { margin: 10px 0 0; padding: 8px 10px; list-style: none; border-top: 1px dashed #d0d5dd; font-size: 12px; color: #475467; }
.ai-sources li { display: flex; gap: 6px; justify-content: space-between; padding: 3px 0; }
.ai-sources span { flex: none; color: #175cd3; }
.ai-hint { color: #667085; font-size: 14px; }
.ai-error { color: #b42318; font-size: 13px; }
.ai-warning { color: #b54708; font-size: 13px; }
.ai-success { color: #027a48; font-size: 13px; }
.ai-link { border: 0; background: none; color: #175cd3; font-size: 12px; cursor: pointer; text-decoration: underline; }
.ai-form { padding: 12px 16px; border-top: 1px solid #e4e7ec; }
.ai-form label { display: block; margin-bottom: 6px; font-size: 12px; }
.ai-form textarea { box-sizing: border-box; width: 100%; resize: none; padding: 10px; border: 1px solid #d0d5dd; border-radius: 8px; font: inherit; }
.ai-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
.ai-actions button { padding: 8px 15px; border: 0; border-radius: 6px; background: #175cd3; color: #fff; cursor: pointer; }
.ai-actions button:disabled { opacity: .5; cursor: not-allowed; }
@media (max-width: 480px) { .ai-panel { right: 16px; bottom: 16px; width: calc(100vw - 32px); height: min(640px, calc(100dvh - 32px)); } .ai-launcher { right: 16px; bottom: 16px; } }
</style>
