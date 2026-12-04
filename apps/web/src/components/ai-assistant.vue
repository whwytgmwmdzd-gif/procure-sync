<template>
  <Teleport to="body">
    <button v-if="!opened" class="ai-launcher" type="button" @click="opened = true">
      AI 助手
    </button>
    <section v-else class="ai-panel" role="dialog" aria-label="AI 助手" aria-modal="false">
      <header class="ai-header">
        <div><strong>AI 助手</strong><small>接入采购知识库 · 回答附引用来源</small></div>
        <button type="button" aria-label="关闭 AI 助手" @click="close">×</button>
      </header>
      <div ref="messagesElement" class="ai-messages" aria-live="polite">
        <p v-if="!messages.length" class="ai-hint">输入采购流程或系统使用问题，回答会检索知识库并标注来源。</p>
        <article v-for="(message, index) in messages" :key="index" :class="['ai-message', message.role]">
          <strong>{{ message.role === 'user' ? '你' : 'AI 助手' }}</strong>
          <p>{{ message.content || (loading ? '正在思考…' : '未收到回复') }}</p>
          <ul v-if="message.content && message.sources?.length" class="ai-sources">
            <li v-for="(source, sourceIndex) in message.sources" :key="`${source.filename}-${source.chunkIndex}`">
              引用 [{{ sourceIndex + 1 }}] · {{ source.filename }}（片段 {{ source.chunkIndex + 1 }}）
              <span>{{ Math.round(source.similarity * 100) }}%</span>
            </li>
          </ul>
        </article>
        <p v-if="warning" class="ai-warning" role="status">{{ warning }}</p>
        <p v-if="error" class="ai-error" role="alert">{{ error }}</p>
      </div>
      <form class="ai-form" @submit.prevent="send">
        <label for="ai-question">你的问题</label>
        <textarea id="ai-question" v-model="input" placeholder="输入问题，点击发送"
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
import { streamAiChat, type AiMessage } from '@/api/ai'

/** 浮层开关，首页与后台共用单个实例。 */
const opened = ref(false)
/** 当前输入仅保存在内存，不写浏览器存储。 */
const input = ref('')
/** 历史消息随退出登录卸载而清除，避免跨账号残留。 */
const messages = ref<AiMessage[]>([])
/** 生成期间禁止重复发送以保持消息顺序。 */
const loading = ref(false)
/** 错误单独展示，不作为下一轮模型上下文。 */
const error = ref('')
/** 知识库不可用等非致命提示，不阻断通用对话。 */
const warning = ref('')
/** 流式追加后保持视口跟随最新消息。 */
const messagesElement = ref<HTMLElement | null>(null)
/** 取消控制器同时中止浏览器读取与服务端上游调用。 */
let controller: AbortController | null = null

/** 停止当前生成，保留已经收到的文字。 */
function stop(): void {
  controller?.abort()
}

/** 关闭时释放正在进行的连接。 */
function close(): void {
  stop()
  opened.value = false
}

/** 以当前历史发起一轮流式对话，并区分用户取消和服务失败。 */
async function send(): Promise<void> {
  const question = input.value.trim()
  if (!question || loading.value) return
  messages.value.push({ role: 'user', content: question })
  const context = messages.value.filter((message) => message.content).slice(-40)
  const responseIndex = messages.value.length
  messages.value.push({ role: 'assistant', content: '' })
  input.value = ''
  error.value = ''
  warning.value = ''
  loading.value = true
  controller = new AbortController()
  try {
    await streamAiChat(
      context,
      controller.signal,
      (text) => {
        messages.value[responseIndex]!.content += text
        void nextTick(() => {
          messagesElement.value?.scrollTo({ top: messagesElement.value.scrollHeight })
        })
      },
      (sources) => {
        messages.value[responseIndex]!.sources = sources
      },
      (message) => {
        warning.value = message
      }
    )
  } catch (cause) {
    if (!controller.signal.aborted) {
      error.value = cause instanceof Error ? cause.message : 'AI 请求失败，请稍后重试'
    }
  } finally {
    loading.value = false
    controller = null
  }
}

onBeforeUnmount(stop)
</script>

<style scoped>
.ai-launcher { position: fixed; right: 24px; bottom: 24px; z-index: 2100; padding: 13px 20px; border: 0; border-radius: 24px; background: #175cd3; color: white; box-shadow: 0 6px 22px #175cd344; cursor: pointer; }
.ai-panel { position: fixed; right: 24px; bottom: 24px; z-index: 2100; display: flex; flex-direction: column; width: min(400px, calc(100vw - 32px)); height: min(590px, calc(100dvh - 48px)); background: #fff; color: #182230; border: 1px solid #dce4ef; border-radius: 16px; box-shadow: 0 12px 48px #18223030; overflow: hidden; }
.ai-header { display: flex; align-items: center; justify-content: space-between; padding: 16px; border-bottom: 1px solid #e4e7ec; }
.ai-header small { display: block; margin-top: 5px; color: #667085; font-size: 12px; }
.ai-header button { border: 0; background: none; font-size: 26px; cursor: pointer; }
.ai-messages { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; }
.ai-message { margin-bottom: 14px; padding: 12px; background: #f2f4f7; border-radius: 10px; overflow-wrap: anywhere; }
.ai-message.user { background: #eff6ff; }
.ai-message strong { font-size: 12px; color: #475467; }
.ai-message p { margin: 6px 0 0; white-space: pre-wrap; font-size: 14px; line-height: 1.6; }
.ai-sources { margin: 10px 0 0; padding: 8px 10px; list-style: none; border-top: 1px dashed #d0d5dd; font-size: 12px; color: #475467; }
.ai-sources li { display: flex; gap: 6px; justify-content: space-between; padding: 3px 0; }
.ai-sources span { flex: none; color: #175cd3; }
.ai-hint { color: #667085; font-size: 14px; }
.ai-error { color: #b42318; font-size: 14px; }
.ai-warning { color: #b54708; font-size: 13px; }
.ai-form { padding: 12px 16px; border-top: 1px solid #e4e7ec; }
.ai-form label { display: block; margin-bottom: 6px; font-size: 12px; }
.ai-form textarea { box-sizing: border-box; width: 100%; resize: none; padding: 10px; border: 1px solid #d0d5dd; border-radius: 8px; font: inherit; }
.ai-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
.ai-actions button { padding: 8px 15px; border: 0; border-radius: 6px; background: #175cd3; color: #fff; cursor: pointer; }
.ai-actions button:disabled { opacity: .5; cursor: not-allowed; }
@media (max-width: 480px) { .ai-panel { right: 16px; bottom: 16px; height: min(590px, calc(100dvh - 32px)); } .ai-launcher { right: 16px; bottom: 16px; } }
</style>
