/** 知识库引用来源，用于在回答下方标注文件名与相似度。 */
export interface AiSource {
  /** 知识库文档的原始文件名。 */
  filename: string
  /** 该文档内的片段序号。 */
  chunkIndex: number
  /** 与用户问题的余弦相似度。 */
  similarity: number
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
  /** 申请事由。 */
  reason: string
  /** 意向供应商名称。 */
  supplier_name?: string | null
  /** 明细列表。 */
  items: AiDraftItem[]
  /** 预计总金额。 */
  total_amount: number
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

/** AI 对话消息，历史仅保存在当前浮层内存。 */
export interface AiMessage {
  /** 消息来源决定模型上下文角色。 */
  role: 'user' | 'assistant'
  /** 纯文本内容，不作为 HTML 渲染。 */
  content: string
  /** 助手回答使用的知识库片段，用户消息不携带。 */
  sources?: AiSource[]
  /** 本轮工具调用过程。 */
  tools?: AiToolStage[]
  /** 等待用户确认的写入操作。 */
  confirmation?: AiConfirmation
  /** 本轮失败原因，可直接重试而不清空历史。 */
  error?: string
  /** 确认创建后的结果。 */
  confirmedRequest?: AiCreatedRequest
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
}

/** 流式回调集合，避免组件关心 SSE 帧格式。 */
export interface AiStreamHandlers {
  /** 收到文字增量。 */
  onContent: (text: string) => void
  /** 收到服务端会话标识，后续轮次回传以复用检查点线程。 */
  onThread?: (threadId: string) => void
  /** 收到知识库引用。 */
  onSources: (sources: AiSource[]) => void
  /** 收到非致命告警。 */
  onWarning: (message: string) => void
  /** 工具开始执行。 */
  onToolCall: (call: AiToolCallEvent) => void
  /** 工具执行完成。 */
  onToolResult: (result: AiToolResultEvent) => void
}

/** AI 服务基地址，Compose 中使用同源路径。 */
function aiBaseUrl(): string {
  return (import.meta.env.VITE_AI_BASE_URL || 'http://localhost:8000').replace(/\/$/, '')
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
  if (eventName === 'sources' && Array.isArray(payload.sources)) {
    handlers.onSources(
      payload.sources.map((source: {
        filename: string
        chunk_index: number
        similarity: number
      }) => ({
        filename: source.filename,
        chunkIndex: source.chunk_index,
        similarity: source.similarity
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
    throw new Error(message)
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
