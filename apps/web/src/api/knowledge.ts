import { aiBaseUrl, aiHeaders } from './ai'

/** 知识库文档生命周期状态。 */
export type KnowledgeDocumentStatus =
  | 'draft'
  | 'pending_review'
  | 'published'
  | 'expired'
  | 'archived'

/** 文档适用范围：全员、指定角色或指定部门。 */
export type KnowledgeVisibilityScope = 'all' | 'roles' | 'departments'

/** 知识库文档列表与详情共用的元数据。 */
export interface KnowledgeDocument {
  /** 文档 UUID。 */
  id: string
  /** 原始文件名。 */
  filename: string
  /** 正文媒体类型。 */
  content_type: string
  /** 当前向量提供方标识。 */
  embedding_provider: string
  /** 按失效时间推导后的有效状态。 */
  status: KnowledgeDocumentStatus
  /** 数据库直接保存的状态。 */
  stored_status: KnowledgeDocumentStatus
  /** 最近一次审核结论：approved、rejected 或空字符串。 */
  review_decision: string
  /** 当前文档的可见范围类型。 */
  visibility_scope: KnowledgeVisibilityScope
  /** 按角色限制时允许访问的角色编码。 */
  visibility_roles: string[]
  /** 按部门限制时允许访问的部门名称。 */
  visibility_departments: string[]
  /** 文档归属部门。 */
  department: string
  /** 生效时间（ISO 8601）。 */
  effective_from: string | null
  /** 失效时间（ISO 8601）。 */
  expires_at: string | null
  /** 当前工作版本号。 */
  current_version_no: number
  /** 历史版本总数。 */
  version_count: number
  /** 当前生效切块数量。 */
  chunk_count: number
  /** 创建人显示名。 */
  created_by: string
  /** 最近修改人显示名。 */
  updated_by: string
  /** 最近审核人显示名。 */
  reviewed_by: string
  /** 最近审核时间（ISO 8601）。 */
  reviewed_at: string | null
  /** 最近发布人显示名。 */
  published_by: string
  /** 最近发布时间（ISO 8601）。 */
  published_at: string | null
  /** 创建时间（ISO 8601）。 */
  created_at: string
  /** 最近更新时间（ISO 8601）。 */
  updated_at: string
  /** 标题、业务版本、切块参数等扩展元数据。 */
  meta: Record<string, unknown>
}

/** 知识库文档分页响应。 */
export interface KnowledgeDocumentPage {
  /** 当前页文档。 */
  items: KnowledgeDocument[]
  /** 满足筛选条件的文档总数。 */
  total: number
  /** 当前页码。 */
  page: number
  /** 每页条数。 */
  page_size: number
  /** 当前库内出现过的部门选项。 */
  departments: string[]
}

/** 文档版本快照摘要，不包含完整正文和向量。 */
export interface KnowledgeVersion {
  /** 版本 UUID。 */
  id: string
  /** 文档内递增版本号。 */
  version_no: number
  /** 该版本的文件名。 */
  filename: string
  /** 该版本的媒体类型。 */
  content_type: string
  /** 版本产生动作：create、edit、publish、rollback、reindex 或 migration。 */
  action: string
  /** 版本创建时的生命周期状态。 */
  lifecycle_status: KnowledgeDocumentStatus
  /** 复制或回滚所依据的源版本号。 */
  source_version_no: number | null
  /** 该版本的切块字符数。 */
  chunk_size: number
  /** 该版本的重叠字符数。 */
  overlap: number
  /** 该版本对应的向量提供方。 */
  embedding_provider: string
  /** 审核人显示名。 */
  reviewed_by: string
  /** 审核时间（ISO 8601）。 */
  reviewed_at: string | null
  /** 发布人显示名。 */
  published_by: string
  /** 发布时间（ISO 8601）。 */
  published_at: string | null
  /** 版本创建人显示名。 */
  created_by: string
  /** 版本创建时间（ISO 8601）。 */
  created_at: string
  /** 操作人、源版本、回滚原因等审计信息。 */
  audit: Record<string, unknown>
  /** 正文长度（字符）。 */
  content_length: number
  /** 该版本快照切块数量。 */
  chunk_count: number
  /** 该版本保存的元数据。 */
  meta: Record<string, unknown>
}

/** 指定版本的切块预览。 */
export interface KnowledgeChunk {
  /** 从零开始的切块序号。 */
  chunk_index: number
  /** 切块正文。 */
  content: string
  /** 切块长度等轻量元数据。 */
  meta: Record<string, unknown>
}

/** 文档治理审计事件。 */
export interface KnowledgeEvent {
  /** 事件 UUID。 */
  id: string
  /** 事件关联版本号。 */
  version_no: number
  /** 事件动作编码。 */
  action: string
  /** 动作发生前状态。 */
  from_status: string
  /** 动作发生后状态。 */
  to_status: string
  /** 操作人 ID。 */
  actor_id: string
  /** 操作人显示名。 */
  actor_name: string
  /** 审核意见、回滚原因等事件附加信息。 */
  detail: Record<string, unknown>
  /** 事件时间（ISO 8601）。 */
  created_at: string
}

/** 文档详情：元数据、当前正文、版本、切块与审计事件。 */
export interface KnowledgeDocumentDetail extends KnowledgeDocument {
  /** 当前工作版本完整正文。 */
  content: string
  /** 按版本号倒序排列的全部版本摘要。 */
  versions: KnowledgeVersion[]
  /** 当前版本的前若干切块预览。 */
  chunks: KnowledgeChunk[]
  /** 当前版本切块总数。 */
  chunks_total: number
  /** 最近五十条审计事件。 */
  events: KnowledgeEvent[]
}

/** 知识库列表查询参数。 */
export interface KnowledgeListParams {
  /** 文件名、标题或部门关键字。 */
  keyword?: string
  /** 生命周期状态筛选。 */
  status?: KnowledgeDocumentStatus | ''
  /** 归属部门筛选。 */
  department?: string
  /** 页码。 */
  page?: number
  /** 每页条数。 */
  page_size?: number
}

/** 新建文档 JSON 请求体。 */
export interface KnowledgeCreatePayload {
  /** 文档文件名。 */
  filename: string
  /** 文档正文。 */
  content: string
  /** 正文媒体类型；未传时后端按默认 text/plain 处理。 */
  content_type?: string
  /** 切块字符数；留空使用服务默认值。 */
  chunk_size?: number
  /** 相邻切块重叠字符数；留空使用服务默认值。 */
  overlap?: number
  /** 业务版本标签。 */
  version?: string
  /** 归属部门。 */
  department?: string
  /** 适用范围类型。 */
  visibility_scope?: KnowledgeVisibilityScope
  /** 按角色限制时的角色编码列表。 */
  visibility_roles?: string[]
  /** 按部门限制时的部门名称列表。 */
  visibility_departments?: string[]
  /** 生效时间。 */
  effective_from?: string | null
  /** 失效时间。 */
  expires_at?: string | null
  /** 标题等扩展元数据。 */
  meta?: Record<string, unknown>
}

/** 编辑文档请求体；未传字段保持原值，日期传空字符串表示清空。 */
export interface KnowledgeUpdatePayload {
  /** 新文件名。 */
  filename?: string
  /** 新正文。 */
  content?: string
  /** 新媒体类型。 */
  content_type?: string
  /** 新切块字符数。 */
  chunk_size?: number
  /** 新重叠字符数。 */
  overlap?: number
  /** 新归属部门。 */
  department?: string
  /** 新适用范围类型。 */
  visibility_scope?: KnowledgeVisibilityScope
  /** 新角色编码列表。 */
  visibility_roles?: string[]
  /** 新部门名称列表。 */
  visibility_departments?: string[]
  /** 新生效时间；空字符串表示清空。 */
  effective_from?: string | null
  /** 新失效时间；空字符串表示清空。 */
  expires_at?: string | null
  /** 合并写入的扩展元数据。 */
  meta?: Record<string, unknown>
}

/** 重建索引结果，reindexed 为 false 表示命中幂等条件。 */
export interface KnowledgeReindexResult {
  /** 是否实际生成新版本。 */
  reindexed: boolean
  /** 处理后当前版本号。 */
  version_no: number
  /** 当前切块数量。 */
  chunk_count: number
  /** 当前向量提供方标识。 */
  embedding_provider: string
  /** 面向用户的结果说明。 */
  message: string
}

/** 解析 FastAPI 错误响应，优先展示可读的中文错误信息。 */
async function knowledgeError(response: Response): Promise<string> {
  try {
    const payload = await response.json() as {
      detail?: string | Array<{ msg?: string }>
      message?: string
    }
    if (typeof payload.detail === 'string') return payload.detail
    if (Array.isArray(payload.detail)) {
      const messages = payload.detail.map((item) => item.msg).filter(Boolean)
      if (messages.length) return messages.join('；')
    }
    if (typeof payload.message === 'string') return payload.message
  } catch {
    // 后端可能返回非 JSON 错误体，继续使用稳定的状态码提示。
  }
  return `请求失败（${response.status}）`
}

/** 携带当前用户令牌访问知识库接口，并统一处理错误响应。 */
async function knowledgeFetch<T>(
  path: string,
  accessToken: string,
  init: RequestInit = {}
): Promise<T> {
  if (!accessToken) throw new Error('登录状态已失效，请重新登录')
  const headers = new Headers(init.headers)
  for (const [key, value] of Object.entries(aiHeaders(accessToken))) {
    headers.set(key, value)
  }
  const response = await fetch(`${aiBaseUrl()}/api/ai/knowledge${path}`, {
    ...init,
    headers
  })
  if (!response.ok) throw new Error(await knowledgeError(response))
  if (response.status === 204) return undefined as T
  return await response.json() as T
}

/** 把表单字段写入 multipart；未定义的字段不发送，以保留后端原值。 */
function appendFormField(form: FormData, key: string, value: unknown): void {
  if (value === undefined) return
  if (Array.isArray(value)) {
    form.append(key, JSON.stringify(value))
    return
  }
  if (value !== null && typeof value === 'object') {
    form.append(key, JSON.stringify(value))
    return
  }
  form.append(key, value === null ? '' : String(value))
}

/** 按文件名推导文本类型，上传保存后仍可准确展示。 */
function contentTypeForFilename(filename: string): string {
  const lower = filename.trim().toLowerCase()
  if (lower.endsWith('.md')) return 'text/markdown'
  if (lower.endsWith('.pdf')) return 'application/pdf'
  return 'text/plain'
}

/** 去掉 JSON 请求中的 undefined 字段，避免把未修改项误传给后端。 */
function cleanPayload<T extends object>(payload: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(payload as Record<string, unknown>)
      .filter(([, value]) => value !== undefined)
  ) as Partial<T>
}

/** 知识库管理接口集合，全部复用当前登录会话的 Bearer 令牌。 */
export const knowledgeApi = {
  /** 按关键字、状态和部门分页查询文档。 */
  list: (params: KnowledgeListParams, accessToken: string) => {
    const query = new URLSearchParams()
    for (const [key, value] of Object.entries(cleanPayload(params))) {
      if (value !== '' && value !== undefined && value !== null) {
        query.set(key, String(value))
      }
    }
    const serialized = query.toString()
    const suffix = serialized ? `?${serialized}` : ''
    return knowledgeFetch<KnowledgeDocumentPage>(
      `/documents${suffix}`,
      accessToken
    )
  },

  /** 读取文档详情、版本历史、切块与审计事件。 */
  detail: (documentId: string, accessToken: string) =>
    knowledgeFetch<KnowledgeDocumentDetail>(
      `/documents/${encodeURIComponent(documentId)}`,
      accessToken
    ),

  /** 新建正文草稿或上传 md、txt、pdf 文件创建草稿。 */
  create: (
    payload: KnowledgeCreatePayload,
    accessToken: string,
    file?: File | null
  ) => {
    if (file) {
      const form = new FormData()
      form.append('file', file)
      appendFormField(form, 'filename', payload.filename || file.name)
      appendFormField(form, 'version', payload.version)
      appendFormField(form, 'department', payload.department)
      appendFormField(form, 'visibility_scope', payload.visibility_scope)
      appendFormField(form, 'visibility_roles', payload.visibility_roles)
      appendFormField(form, 'visibility_departments', payload.visibility_departments)
      appendFormField(form, 'effective_from', payload.effective_from)
      appendFormField(form, 'expires_at', payload.expires_at)
      appendFormField(form, 'chunk_size', payload.chunk_size)
      appendFormField(form, 'overlap', payload.overlap)
      appendFormField(form, 'meta', payload.meta)
      return knowledgeFetch<KnowledgeDocumentDetail>('/documents', accessToken, {
        method: 'POST',
        body: form
      })
    }
    return knowledgeFetch<KnowledgeDocumentDetail>('/documents', accessToken, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...cleanPayload(payload),
        content_type: payload.content_type || contentTypeForFilename(payload.filename)
      })
    })
  },

  /** 编辑文档并生成新的草稿版本；上传文件时使用 multipart 替换正文。 */
  update: (
    documentId: string,
    payload: KnowledgeUpdatePayload,
    accessToken: string,
    file?: File | null
  ) => {
    if (file) {
      const form = new FormData()
      form.append('file', file)
      for (const key of [
        'filename',
        'department',
        'visibility_scope',
        'visibility_roles',
        'visibility_departments',
        'effective_from',
        'expires_at',
        'chunk_size',
        'overlap',
        'meta'
      ] as const) {
        appendFormField(form, key, payload[key])
      }
      return knowledgeFetch<KnowledgeDocumentDetail>(
        `/documents/${encodeURIComponent(documentId)}`,
        accessToken,
        { method: 'PUT', body: form }
      )
    }
    return knowledgeFetch<KnowledgeDocumentDetail>(
      `/documents/${encodeURIComponent(documentId)}`,
      accessToken,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cleanPayload(payload))
      }
    )
  },

  /** 将草稿提交审核。 */
  submit: (documentId: string, accessToken: string) =>
    knowledgeFetch<KnowledgeDocumentDetail>(
      `/documents/${encodeURIComponent(documentId)}/submit`,
      accessToken,
      { method: 'POST' }
    ),

  /** 审核通过或驳回待审文档。 */
  review: (
    documentId: string,
    decision: 'approved' | 'rejected',
    comment: string,
    accessToken: string
  ) =>
    knowledgeFetch<KnowledgeDocumentDetail>(
      `/documents/${encodeURIComponent(documentId)}/review`,
      accessToken,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision, comment })
      }
    ),

  /** 发布已经审核通过的待审版本。 */
  publish: (documentId: string, accessToken: string) =>
    knowledgeFetch<KnowledgeDocumentDetail>(
      `/documents/${encodeURIComponent(documentId)}/publish`,
      accessToken,
      { method: 'POST' }
    ),

  /** 归档文档，保留全部历史版本但停止参与检索。 */
  archive: (documentId: string, accessToken: string) =>
    knowledgeFetch<KnowledgeDocumentDetail>(
      `/documents/${encodeURIComponent(documentId)}/archive`,
      accessToken,
      { method: 'POST' }
    ),

  /** 读取全部版本摘要。 */
  versions: (documentId: string, accessToken: string) =>
    knowledgeFetch<{ items: KnowledgeVersion[] }>(
      `/documents/${encodeURIComponent(documentId)}/versions`,
      accessToken
    ),

  /** 分页读取指定版本或当前版本的切块预览。 */
  chunks: (
    documentId: string,
    accessToken: string,
    options: { version_no?: number; offset?: number; limit?: number } = {}
  ) => {
    const query = new URLSearchParams()
    if (options.version_no) query.set('version_no', String(options.version_no))
    if (options.offset !== undefined) query.set('offset', String(options.offset))
    if (options.limit !== undefined) query.set('limit', String(options.limit))
    const serialized = query.toString()
    const suffix = serialized ? `?${serialized}` : ''
    return knowledgeFetch<{
      version_no: number
      items: KnowledgeChunk[]
      total: number
      offset: number
      limit: number
    }>(
      `/documents/${encodeURIComponent(documentId)}/chunks${suffix}`,
      accessToken
    )
  },

  /** 回滚到指定版本并生成带审计的新发布版本。 */
  rollback: (
    documentId: string,
    versionNo: number,
    reason: string,
    accessToken: string
  ) =>
    knowledgeFetch<KnowledgeDocumentDetail>(
      `/documents/${encodeURIComponent(documentId)}/rollback`,
      accessToken,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version_no: versionNo, reason })
      }
    ),

  /** 重新切分并重嵌入；相同指纹重复请求时幂等返回。 */
  reindex: (
    documentId: string,
    accessToken: string,
    options: { chunk_size?: number; overlap?: number } = {}
  ) =>
    knowledgeFetch<KnowledgeReindexResult>(
      `/documents/${encodeURIComponent(documentId)}/reindex`,
      accessToken,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cleanPayload(options))
      }
    )
}
