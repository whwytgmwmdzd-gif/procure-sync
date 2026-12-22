<template>
  <el-card class="management-card knowledge-card">
    <template #header>
      <div class="toolbar">
        <BusinessHeading
          code="KB"
          title="知识库管理"
          description="维护采购制度文档的可见范围、审核发布、版本快照与检索索引。"
        />
        <div class="toolbar-actions knowledge-toolbar__filters">
          <el-input
            v-model="filters.keyword"
            clearable
            placeholder="文件名、标题或部门"
            @keyup.enter="applyFilters"
            @clear="applyFilters"
          />
          <el-select
            v-model="filters.status"
            clearable
            placeholder="全部状态"
            class="knowledge-filter-select"
            @change="applyFilters"
          >
            <el-option
              v-for="option in statusOptions"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
          <el-select
            v-model="filters.department"
            clearable
            filterable
            placeholder="全部部门"
            class="knowledge-filter-select"
            @change="applyFilters"
          >
            <el-option
              v-for="department in departments"
              :key="department"
              :label="department"
              :value="department"
            />
          </el-select>
          <el-button :loading="loading" @click="applyFilters">查询</el-button>
          <el-button v-if="canManage" type="primary" @click="openCreate">上传 / 新建</el-button>
        </div>
      </div>
    </template>

    <div class="knowledge-pane">
      <div class="knowledge-table-wrap">
        <el-table
          v-loading="loading"
          :data="documents"
          border
          height="100%"
          empty-text="暂无符合条件的知识库文档"
          @row-dblclick="openDetail"
        >
          <el-table-column label="文档" min-width="250">
            <template #default="{ row }">
              <div class="knowledge-doc-name">
                <strong>{{ documentTitle(row) }}</strong>
                <span v-if="row.meta.title && row.meta.title !== row.filename">{{ row.filename }}</span>
                <span v-if="row.meta.version" class="knowledge-version-tag">版本 {{ row.meta.version }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="104">
            <template #default="{ row }">
              <el-tag :type="statusTagType(row.status)" effect="light">
                {{ statusLabel(row) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="可见范围" min-width="170">
            <template #default="{ row }">{{ visibilityLabel(row) }}</template>
          </el-table-column>
          <el-table-column label="归属部门" width="120">
            <template #default="{ row }">{{ row.department || '—' }}</template>
          </el-table-column>
          <el-table-column label="版本" width="96">
            <template #default="{ row }">v{{ row.current_version_no }} / {{ row.version_count }}</template>
          </el-table-column>
          <el-table-column label="切块" width="88">
            <template #default="{ row }">{{ row.chunk_count }}</template>
          </el-table-column>
          <el-table-column label="最近更新" min-width="176">
            <template #default="{ row }">{{ formatDateTime(row.updated_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="252" fixed="right">
            <template #default="{ row }">
              <el-button size="small" @click="openDetail(row)">详情</el-button>
              <el-button
                v-if="canManage && canEdit(row)"
                size="small"
                @click="openEdit(row)"
              >
                编辑
              </el-button>
              <el-button
                v-if="canManage && canSubmit(row)"
                size="small"
                type="primary"
                plain
                @click="submitDocument(row)"
              >
                送审
              </el-button>
              <el-button
                v-if="canManage && canPublish(row)"
                size="small"
                type="success"
                @click="publishDocument(row)"
              >
                发布
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="knowledge-pagination">
        <span>共 {{ total }} 篇文档</span>
        <el-pagination
          background
          layout="sizes, prev, pager, next"
          :total="total"
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          @current-change="handlePageChange"
          @size-change="handlePageSizeChange"
        />
      </div>
    </div>
  </el-card>

  <el-drawer
    v-model="drawerVisible"
    size="min(880px, 100%)"
    class="knowledge-drawer-shell"
    destroy-on-close
  >
    <template #header>
      <div class="knowledge-drawer__header">
        <span class="knowledge-drawer__eyebrow">知识库文档</span>
        <h2>{{ detail ? documentTitle(detail) : '文档详情' }}</h2>
        <span v-if="detail?.meta.title && detail.meta.title !== detail.filename" class="knowledge-drawer__filename">
          {{ detail.filename }}
        </span>
      </div>
    </template>

    <div v-loading="detailLoading" class="knowledge-drawer">
      <template v-if="detail">
        <div class="knowledge-drawer__summary">
          <div class="knowledge-drawer__status-line">
            <el-tag :type="statusTagType(detail.status)" effect="light">
              {{ statusLabel(detail) }}
            </el-tag>
            <span>当前 v{{ detail.current_version_no }} · {{ detail.chunk_count }} 个切块 · {{ detail.embedding_provider }}</span>
          </div>

          <div v-if="canManage" class="knowledge-drawer__actions">
            <el-button v-if="canEdit(detail)" @click="openEdit(detail)">编辑</el-button>
            <el-button v-if="canSubmit(detail)" type="primary" @click="submitDocument(detail)">
              提交审核
            </el-button>
            <el-button
              v-if="canApprove(detail)"
              type="success"
              @click="reviewDocument(detail, 'approved')"
            >
              审核通过
            </el-button>
            <el-button
              v-if="canReject(detail)"
              type="warning"
              plain
              @click="reviewDocument(detail, 'rejected')"
            >
              驳回
            </el-button>
            <el-button v-if="canPublish(detail)" type="primary" @click="publishDocument(detail)">
              发布
            </el-button>
            <el-button v-if="canArchive(detail)" type="danger" plain @click="archiveDocument(detail)">
              归档
            </el-button>
            <el-button @click="openReindex(detail)">重建索引</el-button>
          </div>

          <el-descriptions :column="2" border size="small" class="knowledge-descriptions">
            <el-descriptions-item label="归属部门">{{ detail.department || '未设置' }}</el-descriptions-item>
            <el-descriptions-item label="可见范围">{{ visibilityLabel(detail) }}</el-descriptions-item>
            <el-descriptions-item label="生效时间">{{ formatDateTime(detail.effective_from) }}</el-descriptions-item>
            <el-descriptions-item label="失效时间">{{ formatDateTime(detail.expires_at) }}</el-descriptions-item>
            <el-descriptions-item label="审核记录">
              {{ detail.reviewed_by ? `${detail.reviewed_by} · ${formatDateTime(detail.reviewed_at)}` : '未审核' }}
            </el-descriptions-item>
            <el-descriptions-item label="发布记录">
              {{ detail.published_by ? `${detail.published_by} · ${formatDateTime(detail.published_at)}` : '未发布' }}
            </el-descriptions-item>
            <el-descriptions-item label="最近修改">
              {{ detail.updated_by || '—' }} · {{ formatDateTime(detail.updated_at) }}
            </el-descriptions-item>
            <el-descriptions-item label="向量空间">{{ detail.embedding_provider }}</el-descriptions-item>
          </el-descriptions>
        </div>

        <el-tabs v-model="activeDrawerTab" class="knowledge-drawer__tabs" @tab-change="handleDrawerTabChange">
          <el-tab-pane label="正文与元数据" name="info">
            <div class="knowledge-content">
              <div class="knowledge-content__meta">
                <span>文件：{{ detail.filename }}</span>
                <span>类型：{{ detail.content_type }}</span>
                <span v-if="detail.meta.version">业务版本：{{ detail.meta.version }}</span>
                <span>内容摘要：{{ contentDigest(detail.meta) }}</span>
              </div>
              <pre class="knowledge-content__body">{{ detail.content }}</pre>
            </div>
          </el-tab-pane>

          <el-tab-pane label="版本历史" name="versions">
            <el-table :data="detail.versions" border size="small" class="knowledge-version-table">
              <el-table-column label="版本" width="92">
                <template #default="{ row }">
                  v{{ row.version_no }}
                  <el-tag
                    v-if="row.version_no === detail.current_version_no"
                    size="small"
                    type="success"
                    effect="plain"
                    class="knowledge-current-version"
                  >
                    当前
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="动作" width="96">
                <template #default="{ row }">{{ versionActionLabel(row.action) }}</template>
              </el-table-column>
              <el-table-column label="状态" width="96">
                <template #default="{ row }">{{ versionStatusLabel(row) }}</template>
              </el-table-column>
              <el-table-column label="审核 / 发布" min-width="190">
                <template #default="{ row }">
                  <div class="knowledge-audit-line">
                    <span>审：{{ row.reviewed_by || '—' }} {{ row.reviewed_at ? `· ${formatDateTime(row.reviewed_at)}` : '' }}</span>
                    <span>发：{{ row.published_by || '—' }} {{ row.published_at ? `· ${formatDateTime(row.published_at)}` : '' }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="切块 / 参数" width="130">
                <template #default="{ row }">{{ row.chunk_count }} 块 / {{ row.chunk_size }}·{{ row.overlap }}</template>
              </el-table-column>
              <el-table-column label="创建时间" min-width="158">
                <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
              </el-table-column>
              <el-table-column label="操作" width="170" fixed="right">
                <template #default="{ row }">
                  <el-button size="small" @click="viewVersionChunks(row)">切块</el-button>
                  <el-button
                    v-if="canManage && row.version_no !== detail.current_version_no"
                    size="small"
                    type="warning"
                    plain
                    @click="rollbackDocument(row)"
                  >
                    回滚
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
          </el-tab-pane>

          <el-tab-pane label="切块预览" name="chunks">
            <div class="knowledge-chunks__toolbar">
              <span>查看版本</span>
              <el-select
                v-model="chunkVersion"
                class="knowledge-chunk-version"
                @change="handleChunkVersionChange"
              >
                <el-option
                  v-for="version in detail.versions"
                  :key="version.id"
                  :label="`v${version.version_no} · ${versionActionLabel(version.action)}`"
                  :value="version.version_no"
                />
              </el-select>
              <span class="knowledge-chunks__count">共 {{ chunksTotal }} 个切块</span>
            </div>
            <div v-loading="chunksLoading" class="knowledge-chunks">
              <article v-for="chunk in chunks" :key="chunk.chunk_index" class="knowledge-chunk">
                <header>
                  <strong>#{{ chunk.chunk_index }}</strong>
                  <span>{{ chunkLength(chunk) }} 字符</span>
                </header>
                <pre>{{ chunk.content }}</pre>
              </article>
              <el-empty v-if="!chunksLoading && !chunks.length" description="该版本暂无切块" />
            </div>
            <el-pagination
              v-if="chunksTotal > chunkPageSize"
              background
              small
              layout="prev, pager, next"
              class="knowledge-chunk-pagination"
              :total="chunksTotal"
              :current-page="chunkPage"
              :page-size="chunkPageSize"
              @current-change="handleChunkPageChange"
            />
          </el-tab-pane>

          <el-tab-pane label="审计记录" name="events">
            <el-table :data="detail.events" border size="small" empty-text="暂无审计事件">
              <el-table-column label="时间" min-width="158">
                <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
              </el-table-column>
              <el-table-column label="版本" width="72">
                <template #default="{ row }">v{{ row.version_no }}</template>
              </el-table-column>
              <el-table-column label="动作" width="106">
                <template #default="{ row }">{{ eventActionLabel(row.action) }}</template>
              </el-table-column>
              <el-table-column label="状态流转" min-width="140">
                <template #default="{ row }">{{ eventStatusText(row) }}</template>
              </el-table-column>
              <el-table-column label="操作人" width="110">
                <template #default="{ row }">{{ row.actor_name || row.actor_id || '系统' }}</template>
              </el-table-column>
              <el-table-column label="详情" min-width="180">
                <template #default="{ row }">{{ eventDetailText(row) }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
        </el-tabs>
      </template>
      <el-empty v-else-if="!detailLoading" description="选择文档后查看详情" />
    </div>
  </el-drawer>

  <el-dialog
    v-model="dialogVisible"
    :title="dialogMode === 'create' ? '上传 / 新建文档' : '编辑文档'"
    width="min(760px, calc(100vw - 24px))"
    :close-on-click-modal="false"
    destroy-on-close
  >
    <div v-loading="formLoading">
      <el-form :model="form" label-width="96px" class="knowledge-form">
        <div class="knowledge-form__grid">
          <el-form-item label="文档名称" required>
            <el-input
              v-model="form.filename"
              maxlength="500"
              placeholder="如 采购制度.md"
              show-word-limit
            />
          </el-form-item>
          <el-form-item v-if="dialogMode === 'create'" label="业务版本">
            <el-input v-model="form.version" maxlength="64" placeholder="如 V2.0，可选" />
          </el-form-item>
          <el-form-item label="文档标题">
            <el-input v-model="form.metaTitle" maxlength="200" placeholder="用于列表与引用展示，可选" />
          </el-form-item>
          <el-form-item label="归属部门">
            <el-select
              v-model="form.department"
              class="knowledge-form__control"
              filterable
              allow-create
              default-first-option
              clearable
              placeholder="选择或输入部门"
            >
              <el-option
                v-for="department in departmentOptions"
                :key="department"
                :label="department"
                :value="department"
              />
            </el-select>
          </el-form-item>
        </div>

        <el-form-item label="上传文件">
          <div class="knowledge-file">
            <el-upload
              action="#"
              accept=".md,.txt,.pdf"
              :auto-upload="false"
              :show-file-list="false"
              :on-change="handleFileChange"
            >
              <el-button>{{ selectedFile ? '重新选择文件' : '选择 md / txt / pdf' }}</el-button>
            </el-upload>
            <span v-if="selectedFile" class="knowledge-file__selected">
              {{ selectedFile.name }}
              <el-button link type="danger" @click="clearSelectedFile">移除</el-button>
            </span>
            <span v-else class="knowledge-file__hint">
              {{ dialogMode === 'create'
                ? '未选择文件时可直接填写下方正文。'
                : '选择文件会替换当前正文；不选择则直接编辑下方正文。' }}
            </span>
          </div>
        </el-form-item>

        <el-form-item v-if="!selectedFile" label="文档正文" :required="dialogMode === 'create'">
          <el-input
            v-model="form.content"
            type="textarea"
            :rows="9"
            resize="vertical"
            placeholder="支持 Markdown 与纯文本，UTF-8 编码"
          />
        </el-form-item>

        <div class="knowledge-form__grid">
          <el-form-item label="可见范围">
            <el-select v-model="form.visibility_scope" class="knowledge-form__control">
              <el-option label="全员可见" value="all" />
              <el-option label="按角色限制" value="roles" />
              <el-option label="按部门限制" value="departments" />
            </el-select>
          </el-form-item>
          <el-form-item
            v-if="form.visibility_scope === 'roles'"
            label="允许角色"
            required
          >
            <el-select
              v-model="form.visibility_roles"
              class="knowledge-form__control"
              multiple
              filterable
              allow-create
              default-first-option
              placeholder="选择或输入角色编码"
            >
              <el-option
                v-for="role in roleOptions"
                :key="role"
                :label="role"
                :value="role"
              />
            </el-select>
          </el-form-item>
          <el-form-item
            v-else-if="form.visibility_scope === 'departments'"
            label="允许部门"
            required
          >
            <el-select
              v-model="form.visibility_departments"
              class="knowledge-form__control"
              multiple
              filterable
              allow-create
              default-first-option
              placeholder="选择或输入部门"
            >
              <el-option
                v-for="department in departmentOptions"
                :key="department"
                :label="department"
                :value="department"
              />
            </el-select>
          </el-form-item>
        </div>

        <div class="knowledge-form__grid">
          <el-form-item label="生效时间">
            <el-date-picker
              v-model="form.effective_from"
              class="knowledge-form__control"
              type="datetime"
              value-format="YYYY-MM-DD HH:mm:ss"
              clearable
              placeholder="留空立即生效（北京时间）"
            />
          </el-form-item>
          <el-form-item label="失效时间">
            <el-date-picker
              v-model="form.expires_at"
              class="knowledge-form__control"
              type="datetime"
              value-format="YYYY-MM-DD HH:mm:ss"
              clearable
              placeholder="留空长期有效（北京时间）"
            />
          </el-form-item>
          <el-form-item label="切块长度">
            <el-input-number
              v-model="form.chunk_size"
              class="knowledge-form__control"
              :min="50"
              :max="10000"
              :step="50"
              :value-on-clear="null"
              controls-position="right"
              placeholder="留空使用默认值"
            />
          </el-form-item>
          <el-form-item label="重叠字符">
            <el-input-number
              v-model="form.overlap"
              class="knowledge-form__control"
              :min="0"
              :max="9999"
              :step="20"
              :value-on-clear="null"
              controls-position="right"
              placeholder="留空使用默认值"
            />
          </el-form-item>
        </div>
      </el-form>
    </div>
    <template #footer>
      <el-button @click="dialogVisible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="submitForm">
        {{ dialogMode === 'create' ? '创建草稿' : '保存新版本' }}
      </el-button>
    </template>
  </el-dialog>

  <el-dialog
    v-model="reindexDialogVisible"
    title="重建索引"
    width="min(480px, calc(100vw - 24px))"
    :close-on-click-modal="false"
  >
    <p class="knowledge-reindex-hint">
      将按当前正文重新切分并生成向量快照。内容、切块参数与向量空间均未变化时不会重复生成版本。
      留空表示沿用当前参数。
    </p>
    <el-form label-width="96px">
      <el-form-item label="切块长度">
        <el-input-number
          v-model="reindexForm.chunk_size"
          class="knowledge-form__control"
          :min="50"
          :max="10000"
          :step="50"
          :value-on-clear="null"
          controls-position="right"
        />
      </el-form-item>
      <el-form-item label="重叠字符">
        <el-input-number
          v-model="reindexForm.overlap"
          class="knowledge-form__control"
          :min="0"
          :max="9999"
          :step="20"
          :value-on-clear="null"
          controls-position="right"
        />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="reindexDialogVisible = false">取消</el-button>
      <el-button type="primary" :loading="reindexSaving" @click="submitReindex">
        开始重建
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { UploadFile } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'

import {
  knowledgeApi,
  type KnowledgeChunk,
  type KnowledgeCreatePayload,
  type KnowledgeDocument,
  type KnowledgeDocumentDetail,
  type KnowledgeDocumentStatus,
  type KnowledgeEvent,
  type KnowledgeUpdatePayload,
  type KnowledgeVersion,
  type KnowledgeVisibilityScope
} from '@/api/knowledge'
import { useUserStore } from '@/stores/user'

/** 知识库状态筛选选项。 */
const statusOptions: Array<{ label: string; value: KnowledgeDocumentStatus }> = [
  { label: '草稿', value: 'draft' },
  { label: '待审 / 待发布', value: 'pending_review' },
  { label: '已发布', value: 'published' },
  { label: '已过期', value: 'expired' },
  { label: '已归档', value: 'archived' }
]

/** 状态展示文案。 */
const STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  pending_review: '待审',
  published: '已发布',
  expired: '已过期',
  archived: '已归档'
}

/** 版本产生动作展示文案。 */
const VERSION_ACTION_LABELS: Record<string, string> = {
  create: '新建',
  edit: '编辑',
  publish: '发布',
  rollback: '回滚',
  reindex: '重建索引',
  migration: '迁移'
}

/** 生命周期事件展示文案。 */
const EVENT_ACTION_LABELS: Record<string, string> = {
  created: '新建',
  edited: '编辑',
  submitted: '提交审核',
  approved: '审核通过',
  rejected: '驳回',
  published: '发布',
  archived: '归档',
  rollback: '回滚',
  reindexed: '重建索引'
}

/** 常用角色编码，允许管理员继续输入自定义角色。 */
const COMMON_ROLES = ['user', 'approver', 'knowledge-admin', 'admin']

/** 新建/编辑弹窗的表单模型。 */
interface KnowledgeFormState {
  /** 文档文件名。 */
  filename: string
  /** 文档正文。 */
  content: string
  /** 新建时的业务版本标签。 */
  version: string
  /** 扩展元数据中的标题。 */
  metaTitle: string
  /** 文档归属部门。 */
  department: string
  /** 可见范围类型。 */
  visibility_scope: KnowledgeVisibilityScope
  /** 按角色限制时的角色编码。 */
  visibility_roles: string[]
  /** 按部门限制时的部门名称。 */
  visibility_departments: string[]
  /** 生效时间（北京时间输入格式）。 */
  effective_from: string | null
  /** 失效时间（北京时间输入格式）。 */
  expires_at: string | null
  /** 切块字符数，null 表示使用服务默认值。 */
  chunk_size: number | null
  /** 重叠字符数，null 表示使用服务默认值。 */
  overlap: number | null
}

/** 当前登录会话，用于接口令牌与按钮权限。 */
const userStore = useUserStore()
/** 是否拥有知识库管理权限。 */
const canManage = computed(() => userStore.can('knowledge:manage'))

/** 列表筛选条件。 */
const filters = reactive({
  /** 文件名、标题或部门关键字。 */
  keyword: '',
  /** 生命周期状态筛选。 */
  status: '' as KnowledgeDocumentStatus | '',
  /** 归属部门筛选。 */
  department: ''
})
/** 当前页码。 */
const page = ref(1)
/** 每页条数。 */
const pageSize = ref(10)
/** 文档总数。 */
const total = ref(0)
/** 当前页文档。 */
const documents = ref<KnowledgeDocument[]>([])
/** 部门筛选选项。 */
const departments = ref<string[]>([])
/** 列表加载状态。 */
const loading = ref(false)

/** 详情抽屉显示状态。 */
const drawerVisible = ref(false)
/** 详情加载状态。 */
const detailLoading = ref(false)
/** 当前详情数据。 */
const detail = ref<KnowledgeDocumentDetail | null>(null)
/** 详情抽屉当前标签页。 */
const activeDrawerTab = ref('info')

/** 切块预览所用版本号。 */
const chunkVersion = ref(1)
/** 切块预览当前页。 */
const chunkPage = ref(1)
/** 切块预览每页数量。 */
const chunkPageSize = 20
/** 切块预览总数。 */
const chunksTotal = ref(0)
/** 当前页切块。 */
const chunks = ref<KnowledgeChunk[]>([])
/** 切块加载状态。 */
const chunksLoading = ref(false)
/** 当前切块版本是否已经加载。 */
const chunksLoaded = ref(false)

/** 新建/编辑弹窗显示状态。 */
const dialogVisible = ref(false)
/** 弹窗模式：create 或 edit。 */
const dialogMode = ref<'create' | 'edit'>('create')
/** 正在编辑的文档 ID。 */
const editingId = ref('')
/** 弹窗加载状态。 */
const formLoading = ref(false)
/** 弹窗保存状态。 */
const saving = ref(false)
/** 新建/编辑表单。 */
const form = reactive<KnowledgeFormState>(defaultForm())
/** 当前选择的本地文件。 */
const selectedFile = ref<File | null>(null)

/** 重建索引弹窗显示状态。 */
const reindexDialogVisible = ref(false)
/** 重建索引保存状态。 */
const reindexSaving = ref(false)
/** 重建索引的目标文档 ID。 */
const reindexTargetId = ref('')
/** 重建索引参数。 */
const reindexForm = reactive<{ chunk_size: number | null; overlap: number | null }>({
  chunk_size: null,
  overlap: null
})

/** 表单角色选项：常用角色加当前已选值。 */
const roleOptions = computed(() => {
  const values = new Set<string>(COMMON_ROLES)
  for (const role of form.visibility_roles) {
    if (role.trim()) values.add(role.trim())
  }
  return [...values]
})

/** 表单部门选项：库内部门加当前填写值。 */
const departmentOptions = computed(() => {
  const values = new Set<string>()
  for (const department of departments.value) {
    if (department.trim()) values.add(department.trim())
  }
  if (form.department.trim()) values.add(form.department.trim())
  for (const department of form.visibility_departments) {
    if (department.trim()) values.add(department.trim())
  }
  return [...values]
})

/** 生成表单初始值，避免新建/编辑之间残留上一份文档数据。 */
function defaultForm(): KnowledgeFormState {
  return {
    filename: '',
    content: '',
    version: '',
    metaTitle: '',
    department: '',
    visibility_scope: 'all',
    visibility_roles: [],
    visibility_departments: [],
    effective_from: null,
    expires_at: null,
    chunk_size: null,
    overlap: null
  }
}

/** 把错误对象整理成可展示文案。 */
function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败，请稍后重试'
}

/** 格式化 ISO 时间为本地可读文本。 */
function formatDateTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

/** 把后端 UTC 时间转换为北京时间输入框格式，避免编辑时偏移。 */
function toBeijingInput(value?: string | null): string | null {
  if (!value) return null
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) {
    return value.replace('T', ' ').slice(0, 19)
  }
  const shifted = new Date(parsed.getTime() + 8 * 60 * 60 * 1000)
  return shifted.toISOString().slice(0, 19).replace('T', ' ')
}

/** 把日期选择器的北京时间文本转为可比较时间戳。 */
function beijingInputTimestamp(value: string): number {
  return new Date(`${value.replace(' ', 'T')}+08:00`).getTime()
}

/** 返回文档列表展示标题，优先使用元数据标题。 */
function documentTitle(document: Pick<KnowledgeDocument, 'filename' | 'meta'>): string {
  return String(document.meta.title || document.filename)
}

/** 状态展示文案；审核通过但尚未发布时明确显示“待发布”。 */
function statusLabel(document: Pick<KnowledgeDocument, 'status' | 'review_decision'>): string {
  if (document.status === 'pending_review' && document.review_decision === 'approved') {
    return '待发布'
  }
  return STATUS_LABELS[document.status] || document.status
}

/** 状态标签颜色，过期使用警示色，其余沿用项目标签语义。 */
function statusTagType(
  status: KnowledgeDocumentStatus
): 'info' | 'warning' | 'success' | 'danger' {
  if (status === 'published') return 'success'
  if (status === 'pending_review') return 'warning'
  if (status === 'expired') return 'danger'
  return 'info'
}

/** 历史版本快照状态展示，按版本记录的 lifecycle_status 翻译。 */
function versionStatusLabel(version: Pick<KnowledgeVersion, 'lifecycle_status'>): string {
  return STATUS_LABELS[version.lifecycle_status] || version.lifecycle_status
}

/** 可见范围展示文案。 */
function visibilityLabel(
  document: Pick<KnowledgeDocument, 'visibility_scope' | 'visibility_roles' | 'visibility_departments'>
): string {
  if (document.visibility_scope === 'roles') {
    return `角色：${document.visibility_roles.join('、') || '未配置'}`
  }
  if (document.visibility_scope === 'departments') {
    return `部门：${document.visibility_departments.join('、') || '未配置'}`
  }
  return '全员可见'
}

/** 版本动作展示文案。 */
function versionActionLabel(action: string): string {
  return VERSION_ACTION_LABELS[action] || action
}

/** 审计动作展示文案。 */
function eventActionLabel(action: string): string {
  return EVENT_ACTION_LABELS[action] || action
}

/** 生命周期状态流转展示。 */
function eventStatusText(event: KnowledgeEvent): string {
  const from = event.from_status ? STATUS_LABELS[event.from_status] || event.from_status : '—'
  const to = event.to_status ? STATUS_LABELS[event.to_status] || event.to_status : '—'
  return `${from} → ${to}`
}

/** 审计事件详情摘要，突出审核意见和回滚原因。 */
function eventDetailText(event: KnowledgeEvent): string {
  const detail = event.detail || {}
  if (typeof detail.reason === 'string' && detail.reason) return `原因：${detail.reason}`
  if (typeof detail.comment === 'string' && detail.comment) return `意见：${detail.comment}`
  if (typeof detail.target_version_no === 'number') return `目标版本 v${detail.target_version_no}`
  const text = JSON.stringify(detail)
  if (!text || text === '{}') return '—'
  return text.length > 84 ? `${text.slice(0, 84)}…` : text
}

/** 正文摘要前 12 位，便于快速核对版本内容。 */
function contentDigest(meta: Record<string, unknown>): string {
  const digest = typeof meta.content_sha256 === 'string' ? meta.content_sha256 : ''
  return digest ? digest.slice(0, 12) : '—'
}

/** 切块字符数，优先读取后端保存的元数据。 */
function chunkLength(chunk: KnowledgeChunk): number {
  const characters = chunk.meta.characters
  return typeof characters === 'number' ? characters : chunk.content.length
}

/** 草稿可编辑。 */
function canEdit(document: Pick<KnowledgeDocument, 'status'>): boolean {
  return document.status === 'draft' || document.status === 'published'
}

/** 草稿可提交审核。 */
function canSubmit(document: Pick<KnowledgeDocument, 'status'>): boolean {
  return document.status === 'draft'
}

/** 待审且尚未通过时可执行审核通过。 */
function canApprove(
  document: Pick<KnowledgeDocument, 'status' | 'review_decision'>
): boolean {
  return document.status === 'pending_review' && document.review_decision !== 'approved'
}

/** 待审文档可驳回，驳回后回到草稿。 */
function canReject(document: Pick<KnowledgeDocument, 'status'>): boolean {
  return document.status === 'pending_review'
}

/** 审核通过且仍处于待审状态时可发布。 */
function canPublish(
  document: Pick<KnowledgeDocument, 'status' | 'review_decision'>
): boolean {
  return document.status === 'pending_review' && document.review_decision === 'approved'
}

/** 未归档文档可执行归档。 */
function canArchive(document: Pick<KnowledgeDocument, 'status'>): boolean {
  return document.status !== 'archived'
}

/** 读取当前页文档并刷新部门选项。 */
async function loadDocuments(): Promise<void> {
  loading.value = true
  try {
    const result = await knowledgeApi.list(
      {
        keyword: filters.keyword.trim(),
        status: filters.status,
        department: filters.department.trim(),
        page: page.value,
        page_size: pageSize.value
      },
      userStore.token
    )
    documents.value = result.items
    total.value = result.total
    departments.value = result.departments
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    loading.value = false
  }
}

/** 应用列表筛选并回到第一页。 */
function applyFilters(): void {
  page.value = 1
  void loadDocuments()
}

/** 切换分页页码。 */
function handlePageChange(nextPage: number): void {
  page.value = nextPage
  void loadDocuments()
}

/** 切换每页条数并回到第一页。 */
function handlePageSizeChange(nextSize: number): void {
  pageSize.value = nextSize
  page.value = 1
  void loadDocuments()
}

/** 重置详情里的切块状态，避免切换文档时残留旧片段。 */
function resetChunkState(document: KnowledgeDocumentDetail): void {
  chunkVersion.value = document.current_version_no
  chunkPage.value = 1
  chunksTotal.value = document.chunks_total
  chunks.value = document.chunks.slice(0, chunkPageSize)
  chunksLoaded.value = false
}

/** 将详情响应同步到抽屉；保留当前打开的标签页。 */
function applyDetail(document: KnowledgeDocumentDetail): void {
  detail.value = document
  resetChunkState(document)
  if (drawerVisible.value && activeDrawerTab.value === 'chunks') {
    void loadChunks(document.current_version_no, 1)
  }
}

/** 打开文档详情抽屉并加载完整信息。 */
async function openDetail(document: KnowledgeDocument): Promise<void> {
  drawerVisible.value = true
  detailLoading.value = true
  activeDrawerTab.value = 'info'
  detail.value = null
  try {
    const response = await knowledgeApi.detail(document.id, userStore.token)
    detail.value = response
    resetChunkState(response)
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    detailLoading.value = false
  }
}

/** 按版本分页加载切块预览。 */
async function loadChunks(versionNo = chunkVersion.value, targetPage = chunkPage.value): Promise<void> {
  if (!detail.value) return
  chunksLoading.value = true
  try {
    const response = await knowledgeApi.chunks(
      detail.value.id,
      userStore.token,
      {
        version_no: versionNo,
        offset: (targetPage - 1) * chunkPageSize,
        limit: chunkPageSize
      }
    )
    chunkVersion.value = response.version_no
    chunkPage.value = targetPage
    chunks.value = response.items
    chunksTotal.value = response.total
    chunksLoaded.value = true
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    chunksLoading.value = false
  }
}

/** 切换详情标签页时按需加载切块。 */
function handleDrawerTabChange(name: string | number): void {
  if (name === 'chunks' && detail.value && !chunksLoaded.value) {
    void loadChunks(chunkVersion.value, chunkPage.value)
  }
}

/** 切换版本后重新加载第一页切块。 */
function handleChunkVersionChange(versionNo: number): void {
  chunkPage.value = 1
  void loadChunks(versionNo, 1)
}

/** 切换切块分页。 */
function handleChunkPageChange(nextPage: number): void {
  void loadChunks(chunkVersion.value, nextPage)
}

/** 从版本历史直接打开对应版本切块。 */
function viewVersionChunks(version: KnowledgeVersion): void {
  activeDrawerTab.value = 'chunks'
  chunkPage.value = 1
  void loadChunks(version.version_no, 1)
}

/** 通用二次确认，返回用户是否确认。 */
async function confirmAction(
  message: string,
  title: string,
  type: 'info' | 'warning' | 'success' = 'warning'
): Promise<boolean> {
  try {
    await ElMessageBox.confirm(message, title, {
      confirmButtonText: '确认',
      cancelButtonText: '取消',
      type
    })
    return true
  } catch {
    return false
  }
}

/** 弹出文本输入框；用户取消时返回 null，必填时阻止空内容。 */
async function promptText(
  message: string,
  title: string,
  required: boolean
): Promise<string | null> {
  try {
    const result = await ElMessageBox.prompt(message, title, {
      confirmButtonText: '确认',
      cancelButtonText: '取消',
      inputType: 'textarea',
      inputPlaceholder: required ? '请输入原因或意见' : '可选填审核意见',
      inputValidator: required
        ? (value: string) => Boolean(value?.trim()) || '请填写内容'
        : undefined
    })
    return String(result.value || '').trim()
  } catch {
    return null
  }
}

/** 提交草稿进入待审。 */
async function submitDocument(document: KnowledgeDocument | KnowledgeDocumentDetail): Promise<void> {
  const confirmed = await confirmAction(
    `确认将“${documentTitle(document)}”提交审核？提交后文档将暂停参与检索。`,
    '提交审核',
    'info'
  )
  if (!confirmed) return
  try {
    const updated = await knowledgeApi.submit(document.id, userStore.token)
    ElMessage.success('文档已提交审核')
    applyDetail(updated)
    await loadDocuments()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

/** 审核通过或驳回待审文档。 */
async function reviewDocument(
  document: KnowledgeDocument | KnowledgeDocumentDetail,
  decision: 'approved' | 'rejected'
): Promise<void> {
  const approved = decision === 'approved'
  const comment = await promptText(
    approved ? '可填写审核意见；通过后仍需单独执行发布。' : '请填写驳回原因，驳回后文档回到草稿。',
    approved ? '审核通过' : '驳回文档',
    !approved
  )
  if (comment === null) return
  try {
    const updated = await knowledgeApi.review(
      document.id,
      decision,
      comment,
      userStore.token
    )
    ElMessage.success(approved ? '审核通过，等待发布' : '已驳回并退回草稿')
    applyDetail(updated)
    await loadDocuments()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

/** 发布审核通过的文档版本。 */
async function publishDocument(document: KnowledgeDocument | KnowledgeDocumentDetail): Promise<void> {
  const confirmed = await confirmAction(
    `确认发布“${documentTitle(document)}”？发布后将生成新的版本快照并按可见范围参与检索。`,
    '发布文档',
    'success'
  )
  if (!confirmed) return
  try {
    const updated = await knowledgeApi.publish(document.id, userStore.token)
    ElMessage.success('文档已发布')
    applyDetail(updated)
    await loadDocuments()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

/** 归档文档，保留历史但不参与检索。 */
async function archiveDocument(document: KnowledgeDocument | KnowledgeDocumentDetail): Promise<void> {
  const confirmed = await confirmAction(
    `确认归档“${documentTitle(document)}”？归档后不再参与检索，历史版本仍可回滚恢复。`,
    '归档文档'
  )
  if (!confirmed) return
  try {
    const updated = await knowledgeApi.archive(document.id, userStore.token)
    ElMessage.success('文档已归档')
    applyDetail(updated)
    await loadDocuments()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

/** 回滚到指定历史版本，生成带审计的新版本。 */
async function rollbackDocument(version: KnowledgeVersion): Promise<void> {
  if (!detail.value) return
  const reason = await promptText(
    `将恢复 v${version.version_no} 的正文、切块与元数据，并生成新的发布版本。请填写回滚原因。`,
    '回滚版本',
    true
  )
  if (reason === null) return
  try {
    const updated = await knowledgeApi.rollback(
      detail.value.id,
      version.version_no,
      reason,
      userStore.token
    )
    ElMessage.success(`已回滚并生成 v${updated.current_version_no}`)
    applyDetail(updated)
    await loadDocuments()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

/** 打开重建索引弹窗，清空上次参数。 */
function openReindex(document: KnowledgeDocument | KnowledgeDocumentDetail): void {
  reindexTargetId.value = document.id
  reindexForm.chunk_size = null
  reindexForm.overlap = null
  reindexDialogVisible.value = true
}

/** 触发重建索引；相同指纹时后端幂等返回且不追加版本。 */
async function submitReindex(): Promise<void> {
  if (!reindexTargetId.value) return
  if (
    reindexForm.chunk_size !== null &&
    reindexForm.overlap !== null &&
    reindexForm.overlap >= reindexForm.chunk_size
  ) {
    ElMessage.warning('重叠字符必须小于切块长度')
    return
  }
  reindexSaving.value = true
  try {
    const result = await knowledgeApi.reindex(
      reindexTargetId.value,
      userStore.token,
      {
        chunk_size: reindexForm.chunk_size ?? undefined,
        overlap: reindexForm.overlap ?? undefined
      }
    )
    if (result.reindexed) {
      ElMessage.success(result.message)
    } else {
      ElMessage.info(result.message)
    }
    reindexDialogVisible.value = false
    await loadDocuments()
    if (detail.value?.id === reindexTargetId.value) {
      const updated = await knowledgeApi.detail(reindexTargetId.value, userStore.token)
      applyDetail(updated)
    }
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    reindexSaving.value = false
  }
}

/** 清空并关闭表单弹窗。 */
function resetDialog(): void {
  Object.assign(form, defaultForm())
  selectedFile.value = null
  editingId.value = ''
}

/** 打开新建/上传草稿弹窗。 */
function openCreate(): void {
  resetDialog()
  dialogMode.value = 'create'
  dialogVisible.value = true
}

/** 读取文档详情后打开编辑弹窗，并生成新的草稿版本。 */
async function openEdit(document: KnowledgeDocument): Promise<void> {
  resetDialog()
  dialogMode.value = 'edit'
  editingId.value = document.id
  dialogVisible.value = true
  formLoading.value = true
  try {
    const response = await knowledgeApi.detail(document.id, userStore.token)
    const currentVersion = response.versions.find(
      (version) => version.version_no === response.current_version_no
    )
    Object.assign(form, {
      filename: response.filename,
      content: response.content,
      version: typeof response.meta.version === 'string' ? response.meta.version : '',
      metaTitle: typeof response.meta.title === 'string' ? response.meta.title : '',
      department: response.department,
      visibility_scope: response.visibility_scope,
      visibility_roles: [...response.visibility_roles],
      visibility_departments: [...response.visibility_departments],
      effective_from: toBeijingInput(response.effective_from),
      expires_at: toBeijingInput(response.expires_at),
      chunk_size: currentVersion?.chunk_size ?? null,
      overlap: currentVersion?.overlap ?? null
    })
  } catch (error) {
    dialogVisible.value = false
    ElMessage.error(errorMessage(error))
  } finally {
    formLoading.value = false
  }
}

/** 处理本地文件选择；文件由接口层通过 multipart 发送。 */
function handleFileChange(uploadFile: UploadFile): void {
  selectedFile.value = uploadFile.raw ?? null
  if (dialogMode.value === 'create' && uploadFile.name) {
    form.filename = uploadFile.name
  }
}

/** 移除待上传文件并恢复正文编辑。 */
function clearSelectedFile(): void {
  selectedFile.value = null
}

/** 校验表单必填项、日期顺序和切块参数。 */
function validateForm(): string {
  const filename = (form.filename || selectedFile.value?.name || '').trim()
  if (!filename) return '请填写文档名称或选择文件'
  if (dialogMode.value === 'create' && !selectedFile.value && !form.content.trim()) {
    return '请填写文档正文或选择文件'
  }
  if (form.visibility_scope === 'roles' && !form.visibility_roles.length) {
    return '按角色限制时至少选择一个角色'
  }
  if (form.visibility_scope === 'departments' && !form.visibility_departments.length) {
    return '按部门限制时至少选择一个部门'
  }
  if (
    form.effective_from &&
    form.expires_at &&
    beijingInputTimestamp(form.expires_at) <= beijingInputTimestamp(form.effective_from)
  ) {
    return '失效时间必须晚于生效时间'
  }
  if (form.chunk_size !== null && (form.chunk_size < 50 || form.chunk_size > 10000)) {
    return '切块长度必须在 50 到 10000 之间'
  }
  if (
    form.chunk_size !== null &&
    form.overlap !== null &&
    (form.overlap < 0 || form.overlap >= form.chunk_size)
  ) {
    return '重叠字符必须非负且小于切块长度'
  }
  return ''
}

/** 组装新建请求体；文件上传模式下正文由后端解析。 */
function buildCreatePayload(): KnowledgeCreatePayload {
  const filename = (form.filename || selectedFile.value?.name || '').trim()
  return {
    filename,
    content: form.content,
    chunk_size: form.chunk_size ?? undefined,
    overlap: form.overlap ?? undefined,
    version: form.version.trim(),
    department: form.department.trim(),
    visibility_scope: form.visibility_scope,
    visibility_roles: form.visibility_scope === 'roles' ? [...form.visibility_roles] : [],
    visibility_departments:
      form.visibility_scope === 'departments' ? [...form.visibility_departments] : [],
    effective_from: form.effective_from?.trim() || null,
    expires_at: form.expires_at?.trim() || null,
    meta: form.metaTitle.trim() ? { title: form.metaTitle.trim() } : {}
  }
}

/** 组装编辑请求体；显式空日期表示清空原有生效/失效时间。 */
function buildUpdatePayload(): KnowledgeUpdatePayload {
  return {
    filename: form.filename.trim(),
    content: selectedFile.value ? undefined : form.content,
    chunk_size: form.chunk_size ?? undefined,
    overlap: form.overlap ?? undefined,
    department: form.department.trim(),
    visibility_scope: form.visibility_scope,
    visibility_roles: form.visibility_scope === 'roles' ? [...form.visibility_roles] : [],
    visibility_departments:
      form.visibility_scope === 'departments' ? [...form.visibility_departments] : [],
    effective_from: form.effective_from?.trim() || '',
    expires_at: form.expires_at?.trim() || '',
    meta: { title: form.metaTitle.trim() }
  }
}

/** 保存新建或编辑表单，成功后刷新列表与已打开的详情。 */
async function submitForm(): Promise<void> {
  const validation = validateForm()
  if (validation) {
    ElMessage.warning(validation)
    return
  }
  saving.value = true
  try {
    const updated =
      dialogMode.value === 'create'
        ? await knowledgeApi.create(buildCreatePayload(), userStore.token, selectedFile.value)
        : await knowledgeApi.update(
            editingId.value,
            buildUpdatePayload(),
            userStore.token,
            selectedFile.value
          )
    ElMessage.success(dialogMode.value === 'create' ? '草稿已创建' : '已生成新的草稿版本')
    dialogVisible.value = false
    await loadDocuments()
    if (detail.value?.id === updated.id) {
      applyDetail(updated)
    }
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void loadDocuments()
})
</script>

<style scoped>
.knowledge-card {
  display: flex;
  flex: 1;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  max-height: none;
}

.knowledge-card :deep(.el-card__header) {
  flex: none;
}

.knowledge-card :deep(.el-card__body) {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  padding: 18px 20px;
}

.knowledge-toolbar__filters {
  flex-wrap: wrap;
}

.knowledge-filter-select {
  width: 132px;
}

.knowledge-pane {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

.knowledge-table-wrap {
  flex: 1;
  min-height: 0;
  border-radius: 10px;
  overflow: hidden;
}

.knowledge-doc-name {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.knowledge-doc-name strong {
  color: var(--ps-ink);
  font-size: 13px;
  overflow-wrap: anywhere;
}

.knowledge-doc-name span {
  color: var(--ps-muted);
  font-size: 11px;
  overflow-wrap: anywhere;
}

.knowledge-doc-name .knowledge-version-tag {
  width: fit-content;
  padding: 1px 7px;
  border: 1px solid var(--ps-line);
  border-radius: 999px;
  background: var(--ps-surface-soft);
  color: var(--ps-mint-strong);
  font-weight: 600;
}

.knowledge-pagination {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  color: var(--ps-muted);
  font-size: 12px;
}

.knowledge-drawer__header {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.knowledge-drawer__eyebrow {
  color: var(--ps-mint-strong);
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 0.1em;
}

.knowledge-drawer__header h2 {
  margin: 0;
  color: var(--ps-ink);
  font-size: 20px;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.knowledge-drawer__filename {
  color: var(--ps-muted);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.knowledge-drawer {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
}

.knowledge-drawer__summary {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.knowledge-drawer__status-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
  color: var(--ps-muted);
  font-size: 12px;
}

.knowledge-drawer__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.knowledge-descriptions :deep(.el-descriptions__label) {
  color: var(--ps-muted);
  font-weight: 600;
}

.knowledge-descriptions :deep(.el-descriptions__content) {
  color: var(--ps-text);
  overflow-wrap: anywhere;
}

.knowledge-drawer__tabs {
  min-width: 0;
}

.knowledge-content {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.knowledge-content__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  color: var(--ps-muted);
  font-size: 12px;
}

.knowledge-content__body {
  margin: 0;
  padding: 14px;
  border: 1px solid var(--ps-line-soft);
  border-radius: 10px;
  background: var(--ps-surface-soft);
  color: var(--ps-text);
  font: 13px/1.75 ui-monospace, SFMono-Regular, Consolas, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 58vh;
  overflow: auto;
}

.knowledge-current-version {
  margin-left: 4px;
}

.knowledge-audit-line {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--ps-muted);
  font-size: 11px;
  line-height: 1.5;
}

.knowledge-chunks__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
  margin-bottom: 10px;
  color: var(--ps-muted);
  font-size: 12px;
}

.knowledge-chunk-version {
  width: 176px;
}

.knowledge-chunks__count {
  margin-left: auto;
}

.knowledge-chunks {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 180px;
}

.knowledge-chunk {
  border: 1px solid var(--ps-line-soft);
  border-radius: 10px;
  background: var(--ps-surface-soft);
  overflow: hidden;
}

.knowledge-chunk header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--ps-line-soft);
  color: var(--ps-muted);
  font-size: 11px;
}

.knowledge-chunk header strong {
  color: var(--ps-mint-strong);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.knowledge-chunk pre {
  margin: 0;
  padding: 11px 12px 13px;
  color: var(--ps-text);
  font: 12px/1.7 ui-monospace, SFMono-Regular, Consolas, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.knowledge-chunk-pagination {
  justify-content: center;
  margin-top: 12px;
}

.knowledge-form__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 18px;
}

.knowledge-form__control {
  width: 100%;
}

.knowledge-file {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  min-width: 0;
}

.knowledge-file__selected {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ps-text);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.knowledge-file__hint {
  color: var(--ps-muted);
  font-size: 12px;
  line-height: 1.6;
}

.knowledge-reindex-hint {
  margin: 0 0 16px;
  color: var(--ps-muted);
  font-size: 12px;
  line-height: 1.7;
}

@media (max-width: 760px) {
  .knowledge-toolbar__filters {
    align-items: stretch;
  }

  .knowledge-filter-select {
    flex: 1 1 130px;
    width: auto;
  }

  .knowledge-pagination {
    justify-content: center;
  }

  .knowledge-form__grid {
    grid-template-columns: 1fr;
  }

  .knowledge-form :deep(.el-form-item) {
    margin-bottom: 14px;
  }

  .knowledge-drawer__actions {
    gap: 6px;
  }

  .knowledge-descriptions :deep(.el-descriptions__table) {
    table-layout: fixed;
  }

  .knowledge-chunks__count {
    margin-left: 0;
  }
}
</style>
