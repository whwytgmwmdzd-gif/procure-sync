/** 知识库引用来源，用于在回答下方标注文件名与相似度。 */
export interface AiSource {
  /** 知识库文档的原始文件名。 */
  filename: string
  /** 该文档内的片段序号。 */
  chunkIndex: number
  /** 与用户问题的余弦相似度。 */
  similarity: number
  /** 来源分层：知识库片段或业务回执，前端据此分组展示。 */
  kind?: 'knowledge' | 'business'
}

/** 工具回执：业务数字的来源接口与观测时间，回答可据此追溯。 */
export interface AiReceipt {
  /** 回执号，写入工具日志并在回答中引用。 */
  result_ref: string
  /** 数据来源接口，例如 GET /inventory/summary。 */
  source_scope: string
  /** 观测时间（ISO 8601）。 */
  observed_at: string
  /** 回执对应状态。 */
  status: string
  /** 本轮回执序号，对应回答中的 [D1]、[D2]。 */
  index?: number
  /** 回执类型，业务数据固定为 business。 */
  kind?: string
}

/** 后端持久化的会话摘要，用于历史记录列表。 */
export interface AiConversationSummary {
  /** 会话 UUID，同时作为后续聊天线程标识。 */
  id: string
  /** 首条用户问题生成的标题。 */
  title: string
  /** 会话创建时间。 */
  createdAt: string
  /** 最近一条消息写入时间。 */
  updatedAt: string
  /** 当前保存的消息数量。 */
  messageCount: number
}

/** 后端返回的完整会话，用于刷新页面后恢复聊天视图。 */
export interface AiConversationDetail {
  /** 会话 UUID。 */
  id: string
  /** 会话标题。 */
  title: string
  /** 会话创建时间。 */
  createdAt: string
  /** 会话最近更新时间。 */
  updatedAt: string
  /** 按时间正序排列的历史消息。 */
  messages: AiMessage[]
}

/** 工具执行阶段，前端据此展示“正在查询/已完成/失败”。 */
export interface AiToolStage {
  /** 模型生成的调用 ID，用于匹配 tool_call 与 tool_result。 */
  id: string
  /** 内部工具名，仅用于逻辑判断。 */
  name: string
  /** 面向用户的中文标签。 */
  label: string
  /** 调用生命周期状态。 */
  status: 'running' | 'done' | 'error' | 'pending'
  /** 一行过程说明，例如“已找到 3 条物料”。 */
  detail: string
  /** 工具回执，展开后可查看来源接口与观测时间。 */
  receipt?: AiReceipt | null
}

/** 待确认采购申请中的一条明细。 */
export interface AiDraftItem {
  /** 物料 ID。 */
  material_id: string
  /** 物料名称。 */
  material_name: string
  /** 物料编码。 */
  material_code?: string
  /** 计量单位。 */
  unit?: string
  /** 申请数量。 */
  quantity: number
  /** 预计单价。 */
  unit_price: number
  /** 预计金额。 */
  amount: number
  /** 明细备注。 */
  remark?: string
}

/** 后端返回的采购申请草案，确认前不会落库。 */
export interface AiDraft {
  /** 申请标题。 */
  title: string
  /** 申请事由；审批草案没有该字段。 */
  reason?: string
  /** 意向供应商名称。 */
  supplier_name?: string | null
  /** 明细列表；审批草案没有明细。 */
  items?: AiDraftItem[]
  /** 预计总金额。 */
  total_amount?: number
  /** 审批草案的采购申请单号。 */
  request_no?: string
  /** 审批草案动作：approve / reject。 */
  action?: string
  /** 审批动作中文名。 */
  action_label?: string
  /** 采购申请标题（与采购申请草案共用 title）。 */
  applicant?: string
  /** 审批意见。 */
  comment?: string
  /** 申请当前状态中文名。 */
  status_label?: string
}

/** 写入类工具的一次性确认凭证。 */
export interface AiConfirmation {
  /** 一次性 token，确认后立即失效。 */
  token: string
  /** 过期时间（ISO 8601）。 */
  expires_at: string
  /** 有效期秒数。 */
  ttl_seconds: number
  /** 待确认草案。 */
  draft: AiDraft
  /** 命中金额、缺价或异常明细等条件时建议转人工复核。 */
  handoff_required?: boolean
  /** 结构化复核原因，前端统一翻译为中文提示。 */
  handoff_reasons?: string[]
}

/** 创建成功的采购申请摘要。 */
export interface AiCreatedRequest {
  /** 数据库主键。 */
  id: string
  /** 业务单号。 */
  requestNo: string
  /** 当前状态。 */
  status: string
}

/** 点踩原因编码，与后端聚合口径和 Bad Case 导出保持一致。 */
export type AiFeedbackReason =
  | 'irrelevant'
  | 'wrong_answer'
  | 'inaccurate_citation'
  | 'incomplete'
  | 'other'

/** 点踩原因的中文选项，弹窗与后端标签保持一致。 */
export const AI_FEEDBACK_REASONS: Array<{ value: AiFeedbackReason; label: string }> = [
  /** 回答没有回应实际问题。 */
  { value: 'irrelevant', label: '答非所问' },
  /** 回答中的结论或数字错误。 */
  { value: 'wrong_answer', label: '答案错误' },
  /** 引用的知识片段与结论不匹配。 */
  { value: 'inaccurate_citation', label: '引用不准' },
  /** 缺少必要信息或关键步骤。 */
  { value: 'incomplete', label: '信息不全' },
  /** 其他未归类的问题。 */
  { value: 'other', label: '其他' }
]

/** 当前用户对一条助手消息的反馈，重复提交时由后端覆盖。 */
export interface AiFeedback {
  /** 反馈记录 UUID。 */
  id: string
  /** 反馈所属登录账号 ID。 */
  userId: string
  /** 关联的 AI 运行 ID，可为空。 */
  runId: string
  /** 关联的会话线程标识。 */
  threadId: string
  /** 被反馈的助手消息标识。 */
  messageId: string
  /** 评价方向：1 点赞，-1 点踩。 */
  rating: 1 | -1
  /** 点踩原因编码列表；点赞时为空数组。 */
  reasons: AiFeedbackReason[]
  /** 可选文字说明。 */
  comment: string
  /** 首次反馈时间。 */
  createdAt: string
  /** 最近修改时间。 */
  updatedAt: string
}

/** AI 对话消息，历史仅保存在当前浮层内存。 */
export interface AiMessage {
  /** 消息标识；新消息流结束后由服务端回填，历史消息使用数据库 UUID。 */
  id?: string
  /** 消息来源决定模型上下文角色。 */
  role: 'user' | 'assistant'
  /** 纯文本内容，不作为 HTML 渲染。 */
  content: string
  /** 本轮运行 ID，用于把用户反馈关联到观测时间线。 */
  runId?: string
  /** 当前登录用户对该助手消息的反馈。 */
  feedback?: AiFeedback
  /** 助手回答使用的知识库片段，用户消息不携带。 */
  sources?: AiSource[]
  /** 本消息保存的非致命告警，重新打开历史会话时继续展示。 */
  warning?: string
  /** 本轮失败的责任方，决定前端给出重试还是补充信息。 */
  errorOwner?: 'user' | 'system' | 'upstream' | 'permission' | 'agent'
  /** 本轮工具调用过程。 */
  tools?: AiToolStage[]
  /** 等待用户确认的写入操作。 */
  confirmation?: AiConfirmation
  /** 本轮失败原因，可直接重试而不清空历史。 */
  error?: string
  /** 确认创建后的结果。 */
  confirmedRequest?: AiCreatedRequest
  /** 确认完成后的动作名称，创建与审批复用同一结果结构。 */
  confirmedLabel?: string
  /** 确认创建失败原因。 */
  confirmError?: string
}

/** 工具调用开始事件。 */
export interface AiToolCallEvent {
  /** 调用 ID。 */
  id: string
  /** 内部工具名。 */
  name: string
  /** 中文展示标签。 */
  display: string
  /** 模型生成的参数。 */
  arguments: Record<string, unknown>
}

/** 工具执行完成事件。 */
export interface AiToolResultEvent extends AiToolCallEvent {
  /** 是否成功。 */
  ok: boolean
  /** 工具返回的业务数据。 */
  data?: Record<string, unknown> | null
  /** 结构化错误。 */
  error?: { code: string; message: string } | null
  /** 写入类工具的待确认信息。 */
  confirmation?: AiConfirmation | null
  /** 运行状态。 */
  status: string
  /** 执行耗时毫秒数。 */
  duration_ms: number
  /** 数据回执，前端可展开查看来源与观测时间。 */
  receipt?: AiReceipt | null
}

/** 流式回调集合，避免组件关心 SSE 帧格式。 */
export interface AiStreamHandlers {
  /** 收到文字增量。 */
  onContent: (text: string) => void
  /** 收到服务端会话标识，后续轮次回传以复用检查点线程。 */
  onThread?: (threadId: string) => void
  /** 收到本轮运行标识，用于反馈关联和运行详情跳转。 */
  onRun?: (runId: string) => void
  /** 收到助手消息持久化后的稳定 ID。 */
  onMessage?: (messageId: string) => void
  /** 收到知识库引用。 */
  onSources: (sources: AiSource[]) => void
  /** 收到非致命告警。 */
  onWarning: (message: string) => void
  /** 工具开始执行。 */
  onToolCall: (call: AiToolCallEvent) => void
  /** 工具执行完成。 */
  onToolResult: (result: AiToolResultEvent) => void
}

/** AI 服务基地址，Compose 中使用同源路径；知识库管理接口复用同一入口。 */
export function aiBaseUrl(): string {
  return (import.meta.env.VITE_AI_BASE_URL || 'http://localhost:8000').replace(/\/$/, '')
}

/** 会话历史与知识库接口要求当前用户令牌，匿名时不附带认证头。 */
export function aiHeaders(accessToken?: string): Record<string, string> {
  return accessToken ? { Authorization: `Bearer ${accessToken}` } : {}
}

/** 把后端消息元数据中的知识库来源恢复成前端展示结构。 */
function conversationSources(meta: Record<string, unknown>): AiSource[] {
  if (!Array.isArray(meta.sources)) return []
  return meta.sources.flatMap((source) => {
    if (!source || typeof source !== 'object') return []
    const item = source as Record<string, unknown>
    if (typeof item.filename !== 'string' || typeof item.similarity !== 'number') return []
    const chunkIndex = item.chunk_index ?? item.chunkIndex
    if (typeof chunkIndex !== 'number') return []
    return [{
      filename: item.filename,
      chunkIndex,
      similarity: item.similarity,
      kind: item.kind === 'business' ? 'business' : 'knowledge'
    }]
  })
}

/** 把后端反馈字段转换为前端驼峰结构。 */
function feedbackFromPayload(payload: {
  id: string
  user_id: string
  run_id?: string
  thread_id?: string
  message_id: string
  rating: 1 | -1
  reasons?: AiFeedbackReason[]
  comment?: string
  created_at: string
  updated_at: string
}): AiFeedback {
  return {
    id: payload.id,
    userId: payload.user_id,
    runId: payload.run_id || '',
    threadId: payload.thread_id || '',
    messageId: payload.message_id,
    rating: payload.rating,
    reasons: payload.reasons || [],
    comment: payload.comment || '',
    createdAt: payload.created_at,
    updatedAt: payload.updated_at
  }
}

/** 解析 AI FastAPI 的可读错误，避免把弃用的默认 500 文案直接展示给用户。 */
async function aiError(response: Response, fallback: string): Promise<string> {
  try {
    const body = await response.json() as {
      detail?: string | Array<{ msg?: string }>
      message?: string
    }
    if (typeof body.detail === 'string') return body.detail
    if (Array.isArray(body.detail)) {
      const messages = body.detail.map((item) => item.msg).filter(Boolean)
      if (messages.length) return messages.join('；')
    }
    if (typeof body.message === 'string') return body.message
  } catch {
    // 错误响应可能不是 JSON，继续使用稳定兜底文案。
  }
  return `${fallback}（${response.status}）`
}

/** 读取当前登录用户最近的历史会话。 */
export async function listAiConversations(accessToken?: string): Promise<AiConversationSummary[]> {
  if (!accessToken) return []
  const response = await fetch(`${aiBaseUrl()}/api/ai/conversations`, {
    headers: aiHeaders(accessToken)
  })
  if (!response.ok) throw new Error(`加载历史会话失败（${response.status}）`)
  const payload = await response.json() as {
    items: Array<{
      id: string
      title: string
      created_at: string
      updated_at: string
      message_count: number
    }>
  }
  return payload.items.map((item) => ({
    id: item.id,
    title: item.title,
    createdAt: item.created_at,
    updatedAt: item.updated_at,
    messageCount: item.message_count
  }))
}

/** 加载指定会话及最近一百条消息。 */
export async function getAiConversation(
  conversationId: string,
  accessToken?: string
): Promise<AiConversationDetail> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const response = await fetch(
    `${aiBaseUrl()}/api/ai/conversations/${encodeURIComponent(conversationId)}`,
    { headers: aiHeaders(accessToken) }
  )
  if (!response.ok) throw new Error(`加载会话失败（${response.status}）`)
  const payload = await response.json() as {
    id: string
    title: string
    created_at: string
    updated_at: string
    messages: Array<{
      id: string
      role: 'system' | 'user' | 'assistant' | 'tool'
      content: string
      meta: Record<string, unknown>
      created_at: string
    }>
  }
  return {
    id: payload.id,
    title: payload.title,
    createdAt: payload.created_at,
    updatedAt: payload.updated_at,
    messages: payload.messages
      .filter((message) => message.role === 'user' || message.role === 'assistant')
      .map((message) => ({
        id: message.id,
        role: message.role as 'user' | 'assistant',
        content: message.content,
        runId: typeof message.meta.run_id === 'string'
          ? message.meta.run_id
          : typeof message.meta.task_id === 'string'
            ? message.meta.task_id
            : undefined,
        sources: conversationSources(message.meta),
        warning: typeof message.meta.warning === 'string' ? message.meta.warning : undefined
      }))
  }
}

/** 删除指定历史会话，后端会级联清理对应消息。 */
export async function deleteAiConversation(
  conversationId: string,
  accessToken?: string
): Promise<void> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const response = await fetch(
    `${aiBaseUrl()}/api/ai/conversations/${encodeURIComponent(conversationId)}`,
    { method: 'DELETE', headers: aiHeaders(accessToken) }
  )
  if (!response.ok) throw new Error(`删除会话失败（${response.status}）`)
}

/**
 * 逐帧解析具名 SSE，保留网络分包之间未完整的 UTF-8 与事件边界。
 * @param messages 当前多轮上下文
 * @param signal 用于停止生成的中止信号
 * @param handlers 文字、来源、告警与工具事件回调
 * @param accessToken 当前登录令牌，工具调用需要转发给 NestJS 校验权限
 * @param threadId 当前会话标识，首次由服务端返回，后续请求复用
 */
export async function streamAiChat(
  messages: AiMessage[],
  signal: AbortSignal,
  handlers: AiStreamHandlers,
  accessToken?: string,
  threadId?: string
): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`
  const response = await fetch(`${aiBaseUrl()}/api/ai/chat`, {
    method: 'POST',
    headers,
    // 引用与工具结果只用于展示，不回传给模型，避免历史上下文膨胀。
    body: JSON.stringify({
      messages: messages.map(({ role, content }) => ({ role, content })),
      use_knowledge_base: true,
      ...(threadId ? { thread_id: threadId } : {})
    }),
    signal
  })
  if (!response.ok) throw new Error(`AI 请求失败（${response.status}）`)
  if (!response.body) throw new Error('浏览器未取得 AI 响应流')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      pending += decoder.decode(value, { stream: !done }).replace(/\r/g, '')
      let boundary = pending.indexOf('\n\n')
      while (boundary >= 0) {
        const frame = pending.slice(0, boundary)
        pending = pending.slice(boundary + 2)
        const eventName = frame.split('\n')
          .find((line) => line.startsWith('event:'))
          ?.slice(6).trim() || 'message'
        const data = frame.split('\n').filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart()).join('\n')
        if (data === '[DONE]') return
        if (data) handleFrame(eventName, JSON.parse(data), handlers)
        boundary = pending.indexOf('\n\n')
      }
      if (done) throw new Error('AI 响应流提前断开，请重试')
    }
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}

/** 按事件名分发，未知事件直接忽略，便于后端未来扩展。 */
function handleFrame(eventName: string, payload: Record<string, unknown>, handlers: AiStreamHandlers): void {
  if (eventName === 'token' && typeof payload.content === 'string') {
    handlers.onContent(payload.content)
    return
  }
  if (eventName === 'thread' && typeof payload.thread_id === 'string') {
    handlers.onThread?.(payload.thread_id)
    return
  }
  if (eventName === 'run' && typeof payload.run_id === 'string') {
    handlers.onRun?.(payload.run_id)
    return
  }
  if (eventName === 'message' && typeof payload.id === 'string') {
    handlers.onMessage?.(payload.id)
    return
  }
  if (eventName === 'sources' && Array.isArray(payload.sources)) {
    handlers.onSources(
      payload.sources.map((source: {
        filename: string
        chunk_index: number
        similarity: number
        kind?: string
      }) => ({
        filename: source.filename,
        chunkIndex: source.chunk_index,
        similarity: source.similarity,
        kind: source.kind === 'business' ? 'business' : 'knowledge'
      }))
    )
    return
  }
  if (eventName === 'warning' && typeof payload.message === 'string') {
    handlers.onWarning(payload.message)
    return
  }
  if (eventName === 'error') {
    const message = typeof payload.message === 'string' ? payload.message : 'AI 服务调用失败'
    // 把责任方挂在 Error 上，调用层据此选择下一步动作而不是一律重试。
    const failure = new Error(message) as Error & { owner?: string }
    failure.owner = typeof payload.owner === 'string' ? payload.owner : 'system'
    throw failure
  }
  if (eventName === 'tool_call') {
    handlers.onToolCall(payload as unknown as AiToolCallEvent)
    return
  }
  if (eventName === 'tool_result') {
    handlers.onToolResult(payload as unknown as AiToolResultEvent)
  }
}

/**
 * 用户确认后创建采购申请，一次性 token 由 AI 服务校验并转发业务接口。
 * @param token 草案返回的确认凭证
 * @param accessToken 当前登录令牌，必须与生成草案时一致
 * @returns 创建成功的采购申请摘要
 */
export async function confirmAiDraft(token: string, accessToken?: string): Promise<AiCreatedRequest> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`
  const response = await fetch(`${aiBaseUrl()}/api/ai/confirm`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ token, confirmed: true })
  })
  if (!response.ok) throw new Error(`确认创建失败（${response.status}）`)
  const payload = await response.json() as {
    ok: boolean
    data?: { request: AiCreatedRequest }
    error?: { message?: string }
  }
  if (!payload.ok || !payload.data?.request) {
    throw new Error(payload.error?.message || '确认创建失败，请重新生成草案')
  }
  return payload.data.request
}

/**
 * 取消待确认草案，服务端会消费 token 并结束对应的 LangGraph 中断。
 * @param token 草案返回的一次性确认凭证
 * @param accessToken 当前登录令牌，必须与生成草案时一致
 */
export async function cancelAiDraft(token: string, accessToken?: string): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`
  const response = await fetch(`${aiBaseUrl()}/api/ai/cancel`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ token })
  })
  if (!response.ok) throw new Error(`取消确认失败（${response.status}）`)
  const payload = await response.json() as { ok: boolean; error?: { message?: string } }
  if (!payload.ok) throw new Error(payload.error?.message || '取消确认失败')
}

/** 读取当前登录用户在指定会话线程内提交过的反馈，用于历史消息回显。 */
export async function listMyAiFeedback(
  threadId: string,
  accessToken?: string
): Promise<AiFeedback[]> {
  if (!accessToken) return []
  const query = threadId ? `?thread_id=${encodeURIComponent(threadId)}` : ''
  const response = await fetch(`${aiBaseUrl()}/api/ai/feedback/mine${query}`, {
    headers: aiHeaders(accessToken)
  })
  if (!response.ok) throw new Error(await aiError(response, '加载反馈失败'))
  const payload = await response.json() as {
    items: Array<Parameters<typeof feedbackFromPayload>[0]>
  }
  return payload.items.map(feedbackFromPayload)
}

/** 新增或修改当前用户对助手消息的反馈；点踩需至少选择一个原因。 */
export async function saveAiFeedback(
  payload: {
    messageId: string
    threadId: string
    runId?: string
    rating: 1 | -1
    reasons: AiFeedbackReason[]
    comment: string
  },
  accessToken?: string
): Promise<AiFeedback> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const response = await fetch(`${aiBaseUrl()}/api/ai/feedback`, {
    method: 'POST',
    headers: {
      ...aiHeaders(accessToken),
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      message_id: payload.messageId,
      thread_id: payload.threadId,
      run_id: payload.runId || null,
      rating: payload.rating,
      reasons: payload.reasons,
      comment: payload.comment
    })
  })
  if (!response.ok) throw new Error(await aiError(response, '保存反馈失败'))
  const body = await response.json() as {
    item: Parameters<typeof feedbackFromPayload>[0]
  }
  return feedbackFromPayload(body.item)
}

/** 撤销当前用户对指定助手消息的反馈。 */
export async function revokeAiFeedback(
  messageId: string,
  accessToken?: string
): Promise<void> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const response = await fetch(
    `${aiBaseUrl()}/api/ai/feedback?message_id=${encodeURIComponent(messageId)}`,
    {
      method: 'DELETE',
      headers: aiHeaders(accessToken)
    }
  )
  if (!response.ok) throw new Error(await aiError(response, '撤销反馈失败'))
}
