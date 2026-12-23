import { aiBaseUrl, aiHeaders } from './ai'

/** AI 工具审计记录，字段与 FastAPI 审计详情契约保持一致。 */
export interface ToolAuditItem {
  /** 审计记录 UUID。 */
  id: string
  /** 审计写入时间（ISO 8601）。 */
  created_at: string
  /** 操作账号 ID。 */
  user_id: string
  /** 操作账号显示名。 */
  user_name: string
  /** 操作时的角色编码。 */
  role: string
  /** 操作账号所属部门。 */
  department: string
  /** 工具函数名。 */
  tool_name: string
  /** 工具中文展示名。 */
  display: string
  /** 读写类型：read / write。 */
  read_write: string
  /** 审计动作，例如 tool_call、confirm_write、cancel_write。 */
  action: string
  /** 脱敏并截断后的参数摘要。 */
  arguments: Record<string, unknown>
  /** 结果状态，例如 succeeded、denied、failed。 */
  result_status: string
  /** 脱敏并截断后的结果摘要。 */
  result: Record<string, unknown>
  /** 失败时的错误信息。 */
  error_message: string
  /** 该工具是否要求人工确认。 */
  confirmation_required: boolean
  /** 确认状态，例如 pending、confirmed、declined、not_required。 */
  confirmation_status: string
  /** 确认人账号 ID；拒绝或取消时为空。 */
  confirmed_by: string
  /** 确认人显示名。 */
  confirmed_by_name: string
  /** 确认时的角色编码。 */
  confirmed_role: string
  /** 确认人所属部门。 */
  confirmed_department: string
  /** 确认时间（ISO 8601）。 */
  confirmed_at: string
  /** 本次调用是否被允许。 */
  allowed: boolean
  /** 被拒绝时的原因编码。 */
  deny_reason: string
  /** 关联运行 ID。 */
  run_id: string
  /** 关联工具 trace ID。 */
  trace_id: string
  /** 关联会话线程标识。 */
  thread_id: string
  /** 关联写操作回执 ID。 */
  receipt_id: string
  /** 业务数据来源接口。 */
  source_scope: string
  /** 工具执行耗时毫秒数。 */
  duration_ms: number
}

/** 审计日志分页响应。 */
export interface ToolAuditPage {
  /** 当前页记录。 */
  items: ToolAuditItem[]
  /** 符合筛选条件的总数。 */
  total: number
  /** 当前页码。 */
  page: number
  /** 每页条数。 */
  page_size: number
}

/** 审计筛选候选值，避免前端扫描全部日志。 */
export interface ToolAuditOptions {
  /** 已出现过的部门列表。 */
  departments: string[]
  /** 已出现过的结果状态列表。 */
  statuses: string[]
  /** 已出现过的操作人选项。 */
  users: Array<{ id: string; name: string }>
  /** 当前注册表里的全部工具。 */
  tools: Array<{ name: string; display: string }>
}

/** 管理员审计列表查询参数。 */
export interface ToolAuditQuery {
  /** 操作人账号 ID。 */
  user_id?: string
  /** 操作人所属部门。 */
  department?: string
  /** 工具函数名。 */
  tool_name?: string
  /** 结果状态。 */
  result_status?: string
  /** 是否允许本次调用。 */
  allowed?: '' | 'allowed' | 'denied'
  /** 读写类型。 */
  read_write?: '' | 'read' | 'write'
  /** 开始时间 ISO 字符串。 */
  from?: string
  /** 结束时间 ISO 字符串。 */
  to?: string
  /** 页码。 */
  page?: number
  /** 每页条数。 */
  page_size?: number
}

/** 解析 FastAPI 错误详情，保证中文提示可直接展示。 */
async function auditError(response: Response, fallback: string): Promise<string> {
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
    // 非 JSON 错误体继续使用状态码兜底文案。
  }
  return `${fallback}（${response.status}）`
}

/** 把查询对象序列化为 URL 查询串并跳过空值。 */
function auditQueryString(params: object): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    search.set(key, String(value))
  }
  const serialized = search.toString()
  return serialized ? `?${serialized}` : ''
}

/** 管理员请求封装，复用当前登录令牌与 AI 服务基地址。 */
async function auditFetch<T>(path: string, accessToken: string): Promise<T> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const headers = new Headers(aiHeaders(accessToken))
  const response = await fetch(`${aiBaseUrl()}/api/ai${path}`, { headers })
  if (!response.ok) throw new Error(await auditError(response, '加载工具审计数据失败'))
  return await response.json() as T
}

/** 读取审计筛选候选项。 */
export function getToolAuditOptions(accessToken: string): Promise<ToolAuditOptions> {
  return auditFetch<ToolAuditOptions>('/audit-logs/options', accessToken)
}

/** 分页查询全量工具审计日志。 */
export function listToolAudits(
  params: ToolAuditQuery,
  accessToken: string
): Promise<ToolAuditPage> {
  return auditFetch<ToolAuditPage>(`/audit-logs${auditQueryString(params)}`, accessToken)
}

/** 查看单条工具审计详情。 */
export async function getToolAudit(auditId: string, accessToken: string): Promise<ToolAuditItem> {
  const payload = await auditFetch<{ item: ToolAuditItem }>(
    `/audit-logs/${encodeURIComponent(auditId)}`,
    accessToken
  )
  return payload.item
}
