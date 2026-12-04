/** 知识库引用来源，用于在回答下方标注文件名与相似度。 */
export interface AiSource {
  /** 知识库文档的原始文件名。 */
  filename: string
  /** 该文档内的片段序号。 */
  chunkIndex: number
  /** 与用户问题的余弦相似度。 */
  similarity: number
}

/** AI 对话消息与 OpenAI 兼容角色，历史仅保存在当前浮层内存。 */
export interface AiMessage {
  /** 消息来源决定模型上下文角色。 */
  role: 'user' | 'assistant'
  /** 纯文本内容，不作为 HTML 渲染。 */
  content: string
  /** 助手回答使用的知识库片段，用户消息不携带。 */
  sources?: AiSource[]
}

/**
 * 逐帧解析 SSE，保留网络分包之间未完整的 UTF-8 与事件边界。
 * @param messages 当前多轮上下文
 * @param signal 用于停止生成的中止信号
 * @param onContent 收到模型文字增量时回调
 * @param onSources 收到知识库引用来源时回调
 * @param onWarning 知识库检索失败等非致命提示
 */
export async function streamAiChat(
  messages: AiMessage[],
  signal: AbortSignal,
  onContent: (text: string) => void,
  onSources?: (sources: AiSource[]) => void,
  onWarning?: (message: string) => void
): Promise<void> {
  const baseUrl = (import.meta.env.VITE_AI_BASE_URL || 'http://localhost:8000').replace(/\/$/, '')
  const response = await fetch(`${baseUrl}/api/ai/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // 引用信息只用于展示，不回传给模型，避免历史上下文膨胀。
    body: JSON.stringify({
      messages: messages.map(({ role, content }) => ({ role, content })),
      use_knowledge_base: true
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
        const data = frame.split('\n').filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart()).join('\n')
        if (data === '[DONE]') return
        if (data) {
          const event = JSON.parse(data)
          if (event.error) throw new Error(event.error.message || 'AI 服务调用失败')
          if (event.type === 'sources' && Array.isArray(event.sources)) {
            onSources?.(
              event.sources.map((source: {
                filename: string
                chunk_index: number
                similarity: number
              }) => ({
                filename: source.filename,
                chunkIndex: source.chunk_index,
                similarity: source.similarity
              }))
            )
          }
          if (event.type === 'warning' && typeof event.message === 'string') {
            onWarning?.(event.message)
          }
          const content = event.choices?.[0]?.delta?.content
          if (typeof content === 'string') onContent(content)
        }
        boundary = pending.indexOf('\n\n')
      }
      if (done) throw new Error('AI 响应流提前断开，请重试')
    }
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}
