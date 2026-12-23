import { aiBaseUrl, aiHeaders } from './ai'

/** 单个 AI 工具的治理策略，与 FastAPI 注册表字段保持一致。 */
export interface ToolGovernance {
  /** 单次执行超时秒数。 */
  timeout: number
  /** 是否幂等；写工具为 false，不允许运行时自动重试。 */
  idempotent: boolean
  /** 允许的额外重试次数。 */
  max_retries: number
  /** 指数退避基数秒数。 */
  retry_backoff_seconds: number
  /** 连续失败达到该次数后熔断。 */
  circuit_failure_threshold: number
  /** 熔断后自动恢复等待秒数。 */
  circuit_reset_seconds: number
  /** 业务数据范围：department 表示按当前账号部门隔离。 */
  data_scope: string
}

/** 工具目录条目，管理员可据此了解模型可调用的能力边界。 */
export interface ToolCatalogItem {
  /** 工具函数名。 */
  name: string
  /** 中文展示名。 */
  display: string
  /** 面向模型的用途说明。 */
  description: string
  /** Pydantic 生成的 JSON Schema。 */
  params_schema: Record<string, unknown>
  /** 是否只读。 */
  read_only: boolean
  /** 读写类型：read / write。 */
  write_type: 'read' | 'write'
  /** 是否必须人工确认。 */
  confirm_required: boolean
  /** 所需权限编码。 */
  required_permissions: string[]
  /** 业务数据来源接口。 */
  source_scope: string
  /** 业务数据范围：department 表示按部门行级隔离。 */
  data_scope: string
  /** 当前是否启用。 */
  enabled: boolean
  /** 超时、重试与熔断策略。 */
  governance: ToolGovernance
}

/** 写操作确认回执的三态与生命周期状态。 */
export type ToolReceiptStatus =
  | 'pending_confirmation'
  | 'succeeded'
  | 'failed'
  | 'unknown'
  | 'cancelled'
  | 'expired'

/** 确认回执详情，覆盖确认人、参数、结果和未知结果处置留痕。 */
export interface ToolReceipt {
  /** 回执 UUID。 */
  id: string
  /** 关联运行或工具 trace ID。 */
  run_id: string
  /** LangGraph 会话线程。 */
  thread_id: string
  /** 幂等键，用于识别重复提交。 */
  idempotency_key: string
  /** 写入工具名。 */
  tool_name: string
  /** 具体业务动作。 */
  action: string
  /** 当前回执状态。 */
  status: ToolReceiptStatus
  /** 确认人账号 ID。 */
  confirmed_by: string
  /** 确认人显示名。 */
  confirmed_by_name: string
  /** 确认时的角色。 */
  confirmed_role: string
  /** 确认时间。 */
  confirmed_at: string
  /** 工具参数摘要。 */
  params: Record<string, unknown>
  /** 用户确认时展示的草案预览。 */
  preview: Record<string, unknown>
  /** 业务成功结果。 */
  result: Record<string, unknown> | null
  /** 失败或未知错误。 */
  error: Record<string, unknown> | null
  /** 业务单号或回执引用。 */
  result_ref: string
  /** 数据来源接口。 */
  source_scope: string
  /** 人工处置结论：succeeded / failed；空表示未处置。 */
  resolution: string
  /** 处置管理员 ID。 */
  resolved_by: string
  /** 处置管理员显示名。 */
  resolved_by_name: string
  /** 处置时间。 */
  resolved_at: string
  /** 处置说明。 */
  resolution_note: string
  /** 回执创建时间。 */
  created_at: string
  /** 最近更新时间。 */
  updated_at: string
}

/** 回执分页响应。 */
export interface ToolReceiptPage {
  /** 当前页记录。 */
  items: ToolReceipt[]
  /** 满足筛选条件的总数。 */
  total: number
  /** 当前页码。 */
  page: number
  /** 每页条数。 */
  page_size: number
}

/** 回执查询参数。 */
export interface ToolReceiptQuery {
  /** 状态筛选。 */
  status?: string
  /** 工具名筛选。 */
  tool_name?: string
  /** 确认人筛选。 */
  user_id?: string
  /** 开始时间 ISO 字符串。 */
  from?: string
  /** 结束时间 ISO 字符串。 */
  to?: string
  /** 页码。 */
  page?: number
  /** 每页条数。 */
  page_size?: number
}

/** 解析 FastAPI 错误详情，保持中文提示可读。 */
async function toolsError(response: Response, fallback: string): Promise<string> {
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

/** 序列化查询对象并跳过空值。 */
function queryString(params: object): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    search.set(key, String(value))
  }
  const serialized = search.toString()
  return serialized ? `?${serialized}` : ''
}

/** 管理员请求封装，复用当前登录令牌与 AI 服务地址。 */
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
  const response = await fetch(`${aiBaseUrl()}/api/ai${path}`, { ...init, headers })
  if (!response.ok) throw new Error(await toolsError(response, '加载工具平台数据失败'))
  return await response.json() as T
}

/** 读取工具目录与当前启用状态。 */
export async function listTools(accessToken: string): Promise<ToolCatalogItem[]> {
  const payload = await adminFetch<{ items: ToolCatalogItem[] }>('/tools', accessToken)
  return payload.items
}

/** 启用或停用指定工具。 */
export async function updateTool(
  name: string,
  enabled: boolean,
  accessToken: string
): Promise<ToolCatalogItem> {
  const payload = await adminFetch<{ item: ToolCatalogItem }>(
    `/tools/${encodeURIComponent(name)}`,
    accessToken,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled })
    }
  )
  return payload.item
}

/** 分页查询确认回执。 */
export function listToolReceipts(
  params: ToolReceiptQuery,
  accessToken: string
): Promise<ToolReceiptPage> {
  return adminFetch<ToolReceiptPage>(`/tool-receipts${queryString(params)}`, accessToken)
}

/** 查看单条回执详情。 */
export async function getToolReceipt(
  receiptId: string,
  accessToken: string
): Promise<ToolReceipt> {
  const payload = await adminFetch<{ item: ToolReceipt }>(
    `/tool-receipts/${encodeURIComponent(receiptId)}`,
    accessToken
  )
  return payload.item
}

/** 对结果未知回执做人工确认或标记失败。 */
export async function resolveToolReceipt(
  receiptId: string,
  resolution: 'succeeded' | 'failed',
  note: string,
  accessToken: string
): Promise<ToolReceipt> {
  const payload = await adminFetch<{ item: ToolReceipt }>(
    `/tool-receipts/${encodeURIComponent(receiptId)}/resolve`,
    accessToken,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ resolution, note })
    }
  )
  return payload.item
}
