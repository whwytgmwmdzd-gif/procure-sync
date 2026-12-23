import { aiBaseUrl, aiHeaders } from './ai'

/** 观测查询时间范围，使用 ISO 8601 时间字符串。 */
export interface ObservabilityRange {
  /** 查询开始时间。 */
  from: string
  /** 查询结束时间。 */
  to: string
}

/** 节点、模型或工具的耗时聚合项。 */
export interface ObservabilityDistributionItem {
  /** 名称：节点名、工具名或模型名。 */
  name: string
  /** 调用次数。 */
  count: number
  /** 平均耗时毫秒。 */
  avg_ms: number
  /** P95 耗时毫秒。 */
  p95_ms: number
  /** 累计耗时毫秒。 */
  total_ms: number
  /** 工具调用成功次数。 */
  success_count?: number
  /** 工具调用失败次数。 */
  failure_count?: number
  /** 工具失败率，0 到 1；无样本时为 null。 */
  failure_rate?: number | null
}

/** 运行维度的汇总指标。 */
export interface ObservabilityRunMetrics {
  /** 时间范围内全部运行数，含等待确认与运行中。 */
  total: number
  /** 已结束运行数，用于成功率与耗时分位数分母。 */
  terminal: number
  /** 正常完成数。 */
  completed: number
  /** 失败数。 */
  failed: number
  /** 取消或客户端断开数。 */
  stopped: number
  /** 等待人工确认数。 */
  waiting_confirmation: number
  /** 等待人工客服处理数；旧后端可能不返回该字段。 */
  waiting_handoff?: number
  /** 仍在执行中的运行数。 */
  running: number
  /** 成功率；无终态样本时为 null。 */
  success_rate: number | null
  /** 失败率；包含失败与中止，无终态样本时为 null。 */
  failure_rate: number | null
  /** 终态运行平均耗时毫秒。 */
  avg_duration_ms: number | null
  /** 终态运行 P95 耗时毫秒。 */
  p95_duration_ms: number | null
}

/** 模型调用、token 与 TTFT 汇总。 */
export interface ObservabilityModelMetrics {
  /** 模型调用 span 数。 */
  calls: number
  /** 每运行首个有内容 token 的模型 span 平均 TTFT。 */
  avg_ttft_ms: number | null
  /** TTFT P95 毫秒。 */
  p95_ttft_ms: number | null
  /** 输入 token 总量。 */
  input_tokens: number
  /** 输出 token 总量。 */
  output_tokens: number
  /** 总 token 量。 */
  total_tokens: number
  /** 按模型名分组的调用分布。 */
  distribution: ObservabilityDistributionItem[]
}

/** 点踩原因分布项。 */
export interface ObservabilityReasonItem {
  /** 原因编码。 */
  reason: string
  /** 中文显示名。 */
  label: string
  /** 点踩次数。 */
  count: number
}

/** 反馈聚合指标。 */
export interface ObservabilityFeedbackMetrics {
  /** 点赞数。 */
  likes: number
  /** 点踩数。 */
  dislikes: number
  /** 点踩原因分布。 */
  reasons: ObservabilityReasonItem[]
}

/** 管理员观测汇总响应。 */
export interface ObservabilitySummary {
  /** 本次查询时间范围。 */
  range: ObservabilityRange
  /** 运行总览指标。 */
  runs: ObservabilityRunMetrics
  /** 模型调用指标。 */
  models: ObservabilityModelMetrics
  /** LangGraph 节点耗时分布。 */
  nodes: ObservabilityDistributionItem[]
  /** 检索、改写与精排耗时分布。 */
  retrieval: ObservabilityDistributionItem[]
  /** 工具调用总量、失败率与分布。 */
  tools: {
    /** 工具调用总次数。 */
    calls: number
    /** 工具失败率。 */
    failure_rate: number | null
    /** 按工具名分组的分布。 */
    distribution: ObservabilityDistributionItem[]
  }
  /** 用户反馈指标。 */
  feedback: ObservabilityFeedbackMetrics
  /** Bad Case 候选数量。 */
  bad_cases: {
    /** Agent 评测候选数。 */
    agent: number
    /** RAG 评测候选数。 */
    rag: number
  }
}

/** 最近运行列表中的一条记录。 */
export interface ObservabilityRunItem {
  /** 运行 UUID。 */
  id: string
  /** 发起用户 ID。 */
  user_id: string
  /** 会话线程标识。 */
  thread_id: string
  /** 持久化会话 UUID。 */
  conversation_id: string
  /** 运行标题，通常来自用户问题摘要。 */
  title: string
  /** 运行状态。 */
  status: string
  /** 停止原因。 */
  stop_reason: string
  /** 运行级错误。 */
  error: Record<string, unknown> | null
  /** 问题与回答摘要等元数据。 */
  metadata: Record<string, unknown>
  /** 活跃执行耗时毫秒。 */
  duration_ms: number
  /** 模型 token 总量。 */
  token_total: number
  /** span 总数。 */
  span_count: number
  /** 工具调用总数。 */
  tool_call_count: number
  /** 开始时间。 */
  created_at: string
  /** 结束时间。 */
  finished_at: string
  /** 最近更新时间。 */
  updated_at: string
  /** 该运行的反馈汇总。 */
  feedback: {
    /** 点赞数。 */
    likes: number
    /** 点踩数。 */
    dislikes: number
    /** 最近一次评分。 */
    latest_rating: 1 | -1 | null
    /** 最近反馈更新时间。 */
    latest_updated_at: string
  }
  /** 已标记的 Bad Case 目标列表。 */
  bad_case_targets: string[]
}

/** 运行列表分页响应。 */
export interface ObservabilityRunPage {
  /** 当前页运行。 */
  items: ObservabilityRunItem[]
  /** 满足筛选条件的总数。 */
  total: number
  /** 当前页码。 */
  page: number
  /** 每页条数。 */
  page_size: number
}

/** 运行详情时间线条目，统一承载 span 与工具调用。 */
export interface ObservabilityTimelineItem {
  /** 条目 UUID。 */
  id: string
  /** 关联运行 UUID。 */
  run_id: string
  /** 展示类型：span 或 tool。 */
  kind: 'span' | 'tool'
  /** 细分类型：node、model、retrieval、tool。 */
  span_kind: string
  /** 节点、模型、检索或工具名称。 */
  name: string
  /** 执行状态。 */
  status: string
  /** 开始时间。 */
  started_at: string
  /** 结束时间。 */
  ended_at: string
  /** 耗时毫秒。 */
  duration_ms: number
  /** 首 token 延迟毫秒，仅模型 span 有值。 */
  ttft_ms: number | null
  /** 输入 token。 */
  input_tokens: number | null
  /** 输出 token。 */
  output_tokens: number | null
  /** 总 token。 */
  total_tokens: number | null
  /** 模型名称。 */
  model_name: string
  /** 提示词版本。 */
  prompt_version: string
  /** 扩展属性。 */
  attributes: Record<string, unknown>
  /** 错误详情。 */
  error: Record<string, unknown> | null
  /** 工具调用参数，仅工具条目有值。 */
  arguments?: Record<string, unknown>
  /** 工具结果回执号。 */
  result_ref?: string
  /** 工具来源接口。 */
  source_scope?: string
}

/** 运行详情中的反馈记录。 */
export interface ObservabilityFeedback {
  /** 反馈 UUID。 */
  id: string
  /** 提交用户 ID。 */
  user_id: string
  /** 关联运行 UUID。 */
  run_id: string
  /** 会话线程标识。 */
  thread_id: string
  /** 被反馈助手消息标识。 */
  message_id: string
  /** 点赞或点踩。 */
  rating: 1 | -1
  /** 点踩原因编码。 */
  reasons: string[]
  /** 可选文字说明。 */
  comment: string
  /** 创建时间。 */
  created_at: string
  /** 更新时间。 */
  updated_at: string
}

/** Bad Case 候选记录。 */
export interface ObservabilityBadCase {
  /** 候选 UUID。 */
  id: string
  /** 关联运行 UUID。 */
  run_id: string
  /** 关联反馈 UUID。 */
  feedback_id: string
  /** 评测集目标。 */
  target: 'agent' | 'rag'
  /** 候选状态。 */
  status: string
  /** 管理员备注。 */
  note: string
  /** 已填写的候选评测字段。 */
  candidate: Record<string, unknown>
  /** 创建管理员 ID。 */
  created_by: string
  /** 创建时间。 */
  created_at: string
  /** 更新时间。 */
  updated_at: string
  /** 用户原始问题。 */
  question?: string
  /** 助手回答摘要。 */
  answer?: string
  /** 所属会话线程。 */
  thread_id?: string
  /** 发起用户 ID。 */
  user_id?: string
  /** 关联反馈评分。 */
  feedback_rating?: number
  /** 关联反馈原因。 */
  feedback_reasons?: string[]
  /** 关联反馈说明。 */
  feedback_comment?: string
}

/** 单次运行详情响应。 */
export interface ObservabilityRunDetail {
  /** 运行基本信息。 */
  run: ObservabilityRunItem
  /** 用户与助手消息摘要。 */
  messages: Array<{ role: 'user' | 'assistant'; content: string }>
  /** 按开始时间排序的节点、工具、模型时间线。 */
  timeline: ObservabilityTimelineItem[]
  /** 运行或时间线条目的错误汇总。 */
  errors: Array<Record<string, unknown>>
  /** 关联用户反馈。 */
  feedback: ObservabilityFeedback[]
  /** 关联 Bad Case 候选。 */
  bad_cases: ObservabilityBadCase[]
}

/** 观测列表通用查询参数。 */
export interface ObservabilityQuery {
  /** 查询开始时间 ISO 字符串。 */
  from?: string
  /** 查询结束时间 ISO 字符串。 */
  to?: string
  /** 未传时间范围时默认最近天数。 */
  days?: number
}

/** 运行列表额外筛选参数。 */
export interface ObservabilityRunQuery extends ObservabilityQuery {
  /** 运行状态筛选。 */
  status?: string
  /** 停止原因筛选。 */
  stop_reason?: string
  /** 页码。 */
  page?: number
  /** 每页条数。 */
  page_size?: number
}

/** 解析 FastAPI 错误详情，保持中文错误可读。 */
async function observabilityError(response: Response, fallback: string): Promise<string> {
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
    // 非 JSON 错误体继续使用状态码兜底。
  }
  return `${fallback}（${response.status}）`
}

/** 把查询对象序列化为 URLSearchParams，并跳过未传字段。 */
function queryString(params: object): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    search.set(key, String(value))
  }
  const serialized = search.toString()
  return serialized ? `?${serialized}` : ''
}

/** 管理员请求封装，复用当前登录令牌与 AI 服务基地址。 */
async function adminFetch<T>(
  path: string,
  accessToken: string,
  init: RequestInit = {}
): Promise<T> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const headers = new Headers(init.headers)
  for (const [key, value] of Object.entries(aiHeaders(accessToken))) {
    headers.set(key, value)
  }
  const response = await fetch(`${aiBaseUrl()}/api/ai/observability${path}`, {
    ...init,
    headers
  })
  if (!response.ok) throw new Error(await observabilityError(response, '加载观测数据失败'))
  return await response.json() as T
}

/** 读取近 N 天或指定时间范围的聚合指标。 */
export function getObservabilitySummary(
  params: ObservabilityQuery,
  accessToken: string
): Promise<ObservabilitySummary> {
  return adminFetch<ObservabilitySummary>(`/summary${queryString(params)}`, accessToken)
}

/** 分页查询近期运行，可按状态、日期与停止原因筛选。 */
export function listObservabilityRuns(
  params: ObservabilityRunQuery,
  accessToken: string
): Promise<ObservabilityRunPage> {
  return adminFetch<ObservabilityRunPage>(`/runs${queryString(params)}`, accessToken)
}

/** 读取单次运行详情、时间线、错误与反馈。 */
export function getObservabilityRunDetail(
  runId: string,
  accessToken: string
): Promise<ObservabilityRunDetail> {
  return adminFetch<ObservabilityRunDetail>(
    `/runs/${encodeURIComponent(runId)}`,
    accessToken
  )
}

/** 查询 Bad Case 候选列表。 */
export async function listObservabilityBadCases(
  accessToken: string,
  target?: 'agent' | 'rag'
): Promise<ObservabilityBadCase[]> {
  const payload = await adminFetch<{ items: ObservabilityBadCase[] }>(
    `/bad-cases${queryString({ target })}`,
    accessToken
  )
  return payload.items
}

/** 把一条运行标记为指定评测目标的 Bad Case 候选。 */
export async function markObservabilityBadCase(
  payload: {
    runId: string
    target: 'agent' | 'rag'
    note: string
    referenceAnswer?: string
    expectedTools?: string[]
    expect?: Record<string, unknown>
    category?: string
    gold?: Array<Record<string, unknown>>
  },
  accessToken: string
): Promise<ObservabilityBadCase> {
  const response = await adminFetch<{ item: ObservabilityBadCase }>(
    '/bad-cases',
    accessToken,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        run_id: payload.runId,
        target: payload.target,
        note: payload.note,
        reference_answer: payload.referenceAnswer || '',
        expected_tools: payload.expectedTools || [],
        expect: payload.expect || {},
        category: payload.category || 'single_turn',
        gold: payload.gold || []
      })
    }
  )
  return response.item
}

/** 取消一个 Bad Case 候选标记。 */
export async function removeObservabilityBadCase(
  caseId: string,
  accessToken: string
): Promise<void> {
  await adminFetch<{ deleted: boolean }>(
    `/bad-cases/${encodeURIComponent(caseId)}`,
    accessToken,
    { method: 'DELETE' }
  )
}

/** 下载指定目标的 Bad Case 候选 YAML，不修改现有正式评测集。 */
export async function downloadObservabilityBadCases(
  target: 'agent' | 'rag',
  accessToken: string
): Promise<void> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const response = await fetch(
    `${aiBaseUrl()}/api/ai/observability/bad-cases/export.yaml${queryString({ target })}`,
    { headers: aiHeaders(accessToken) }
  )
  if (!response.ok) {
    throw new Error(await observabilityError(response, '导出 Bad Case 失败'))
  }
  const blob = await response.blob()
  const disposition = response.headers.get('content-disposition') || ''
  const filenameMatch = disposition.match(/filename="?([^";]+)"?/i)
  const filename = filenameMatch?.[1] || `bad-cases-${target}.yaml`
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}
