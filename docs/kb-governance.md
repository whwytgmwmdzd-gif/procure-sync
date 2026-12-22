# 知识库文档治理与检索鉴权

本文记录第 1 阶段 B 的文档生命周期、版本快照、检索级权限过滤、管理接口与页面入口。
实现沿用现有架构：知识库数据仍位于 `ai` schema，管理权限仍由 NestJS 登录会话返回，
FastAPI 只转发 Bearer 令牌并通过 `/auth/session` 获取当前用户的角色、部门与权限。

## 状态机

```text
  draft ──送审──► pending_review ──审核通过──► publish ──► published
    ▲                  │                                     │
    └──────驳回────────┘                                     ├──到达 expires_at──► expired
                                                             └──归档──► archived
```

| 动作 | 允许的起始状态 | 结果 | 说明 |
| --- | --- | --- | --- |
| `submit` 送审 | `draft` | `pending_review` | 清空上一轮审核结论与审核人，等待审核。 |
| `review approved` 审核通过 | `pending_review` | `pending_review` | 写入 `review_decision=approved`、审核人和审核时间；状态仍是待审，等待发布。 |
| `review rejected` 驳回 | `pending_review` | `draft` | 记录驳回意见与审核人，退回草稿后可继续编辑或重新送审。 |
| `publish` 发布 | `pending_review` 且已审核通过 | `published` | 生成新版本快照，记录审核人与发布人、时间。未通过审核直接发布返回 422。 |
| `edit` 编辑 | `draft` 或 `published` | `draft` | 总是生成新的草稿版本；既有已发布版本仍保留在版本历史，当前文档在新版本重新发布前不参与检索。 |
| `archive` 归档 | 非 `archived` | `archived` | 软件归档，不物理删除版本；归档后不参与检索。 |
| `rollback` 回滚 | 任意现有文档 | 由服务生成新的 `published` 版本 | 目标版本若已经超过 `expires_at`，按时间推导仍显示并过滤为 `expired`。 |
| `expired` 过期 | `published` 且 `expires_at <= now()` | 有效状态为 `expired` | 过期由时间推导，不改写历史发布事实，也不删除索引；检索直接按时间条件排除。 |

非法流转（例如草稿直接发布、已发布直接送审、待审未通过发布、归档再次归档等）
由 `services/knowledge.py::validate_transition` 拒绝并返回 422，前端不会隐藏校验，
即使直接调用接口也会被服务端再次拦截。

## 权限矩阵

### 权限点

| 权限编码 | 含义 | 默认范围 |
| --- | --- | --- |
| `knowledge:view` | 读取知识库管理列表、详情、版本、切块与审计记录 | 管理员、`knowledge-admin` 角色 |
| `knowledge:manage` | 上传/新建、编辑、送审、审核、发布、归档、回滚、重建索引 | 管理员、`knowledge-admin` 角色 |

- `apps/api/src/common/auth/permissions.ts` 的 `ALL_PERMISSION_CODES` 与权限目录已登记
  `knowledge:view`、`knowledge:manage`，管理员始终拥有全部权限。
- Prisma 迁移 `apps/api/prisma/migrations/20261222010000_knowledge_governance/migration.sql`
  幂等创建内置角色 `knowledge-admin`（知识库管理员），并写入上述两个权限；已存在的角色权限不会被覆盖。
- `apps/api` 的登录会话 `/api/auth/session` 与登录响应新增 `department`，取值为 `users.department`；
  该列未迁移时读取会降级为空字符串，不阻断历史账号登录。
- `apps/ai/app/tools/permissions.py` 同步映射 Nest 权限编码，供工具权限矩阵与知识库鉴权共用。

### 操作权限

| 操作 | 所需权限 | 说明 |
| --- | --- | --- |
| 列表、详情、版本列表、切块预览 | `knowledge:view` 或 `knowledge:manage` | `knowledge-admin` 只读或管理角色都可用。 |
| 上传、新建、编辑、送审、审核、发布、归档、回滚、重建索引 | `knowledge:manage` | 普通用户、只读角色返回 403。 |
| 兼容旧接口 `POST /api/ai/documents` | `knowledge:manage` | 管理员上传后直接发布，保持旧调用返回结构。 |

### 文档级检索可见范围

每篇文档支持 `visibility_scope`：

| 范围 | 匹配规则 |
| --- | --- |
| `all` | 全员可见。 |
| `roles` | 当前用户 `role` 在 `visibility_roles` 中。 |
| `departments` | 当前用户 `department` 在 `visibility_departments` 中。 |

检索在数据库召回阶段过滤，而不是拿到结果后再裁剪：

1. **状态与时间**：`status = 'published'`，`effective_from` 未到或为空，`expires_at` 为空或未到期；
   同时兼容旧数据写在 `meta.effective_from` 中的日期。
2. **可见范围**：`visibility_scope='all'`、管理员/知识库管理员、角色交集命中和部门交集命中之一。
3. 向量召回 `ai.chunks ... JOIN ai.documents` 与词法召回 `pg_trgm` 使用同一组条件，再融合排序。
4. `retrieve_sources` 只从过滤后的命中生成 `sources` 与 `[K1]` 提示词；工具列表中没有知识库文档列出工具，
   引用和工具结果不会返回无权文档。
5. 匿名访问（无有效会话）只能命中 `visibility_scope='all'` 的已发布文档；已登录用户的部门/角色来自
   实时 `/auth/session`，权限撤销后下一轮检索立即生效。

草稿、待审、过期、归档文档默认不参与任何检索，也不进入聊天的 `sources` 事件。

## 版本、快照与回滚语义

### 存储

| 表 | 作用 |
| --- | --- |
| `ai.documents` | 文档当前工作状态、当前版本号、可见范围、部门、生效/失效时间和最近审核/发布审计。 |
| `ai.document_versions` | 不可变版本快照：正文、文件名、切块参数、元数据、动作、生命周期状态、审核人与时间、发布人与时间、源版本、审计 JSON 与重建指纹。 |
| `ai.document_version_chunks` | 对应版本的切块正文、向量与轻量元数据；只在当前 `ai.chunks` 之外保留历史快照。 |
| `ai.document_events` | 独立审计轨迹：新建、编辑、送审、审核通过/驳回、发布、归档、回滚、重建索引及操作人、意见。 |

### 关键规则

- **发布**：从当前待审版本复制内容与切块向量，生成新的 `version_no` 与 `action='publish'` 快照；
  记录审核人、审核时间、发布人、发布时间，并把该版本设为当前版本。
- **编辑**：总是创建 `version_no = 当前 + 1` 的 `draft` 版本。正文或切块参数变化时重新切分/嵌入并写工作切块；
  仅元数据变化时复制旧版本切块。历史已发布版本不删除、不覆盖。
- **回滚**：请求指定历史 `version_no`，服务在当前文档行锁内生成一个 `version_no = 当前 + 1` 的新版本，
  `action='rollback'`，复制目标版本正文、切块向量与规范化元数据，并把审核/发布人写为本次回滚操作人；
  `audit` 中记录 `target_version_no` 与 `reason`。历史版本和审计事件不物理删除。
- **幂等重建索引**：指纹由 `chunk_size`、`overlap`、`embedding_provider`、`embedding_dim` 与正文 SHA-256
  组成。当前版本指纹相同且版本快照/工作切块数量一致时直接返回 `reindexed=false`，不调用嵌入模型、不新增版本；
  指纹变化时重新切分和重嵌入并生成 `action='reindex'` 新版本。

## 迁移步骤

### 1. 业务库（NestJS / Prisma）

```powershell
pnpm --filter api db:migrate
```

迁移 `20261222010000_knowledge_governance` 只做两件事：

1. `ALTER TABLE users ADD COLUMN IF NOT EXISTS department TEXT`，可为空，历史账号默认未设置部门。
2. 幂等插入 `knowledge-admin` 角色及其两个知识库权限；不覆盖后续管理员在页面上调整的角色权限。

该迁移可重复执行；在已有库上再次执行时 `IF NOT EXISTS` 与 `ON CONFLICT DO NOTHING` 保证无副作用。

### 2. AI 库（`ai` schema）

```powershell
cd apps/ai
.venv\Scripts\python -m app.db.init
```

`initialize()` 在事务与 advisory lock 内执行，可重复运行：

- 为 `ai.documents` 补兼容列，列默认值保证旧文档自动成为 `status='published'`、`visibility_scope='all'`、
  空部门、空角色/部门列表；
- 从旧 `meta.effective_from` 与 `meta.department` 回填正式列（只对合法格式回填，非法旧值保留在 meta，不会导致检索 SQL 转换失败）；
- 创建 `ai.document_versions`、`ai.document_version_chunks`、`ai.document_events` 及索引；
- 为没有版本记录的旧文档补第 1 版 `action='migration'` 快照；旧库不保存原始正文时，用现有切块按序号拼接重建审计基线；
- 旧文档仍为已发布且全员可见，因此迁移后既有检索、聊天来源与匿名访问行为不变。

### 回滚方法

1. **应用回滚（推荐）**：停止新版本部署后切回上一版镜像或 `git revert` 本次提交；旧代码不会读取新增的
   `ai.document_versions`、`document_version_chunks`、`document_events` 和 `users.department`，可以保留表与列，
   避免数据丢失。旧代码继续按原有 `ai.documents`/`ai.chunks` 读取当前文档，迁移后的旧文档仍为全员可见的已发布状态。
2. **Prisma 迁移回滚**：确认旧 API 不再运行并备份后，可手动执行以下清理（不包含在自动迁移中）：

```sql
DELETE FROM role_permissions
WHERE role_id IN (SELECT id FROM roles WHERE code = 'knowledge-admin');
DELETE FROM roles WHERE code = 'knowledge-admin';
ALTER TABLE users DROP COLUMN IF EXISTS department;
```

3. **AI 库清理**：确认不再需要版本审计且已备份后，才考虑

```sql
DROP TABLE IF EXISTS ai.document_events;
DROP TABLE IF EXISTS ai.document_version_chunks;
DROP TABLE IF EXISTS ai.document_versions;
ALTER TABLE ai.documents
  DROP COLUMN IF EXISTS status,
  DROP COLUMN IF EXISTS review_decision,
  DROP COLUMN IF EXISTS visibility_scope,
  DROP COLUMN IF EXISTS visibility_roles,
  DROP COLUMN IF EXISTS visibility_departments,
  DROP COLUMN IF EXISTS department,
  DROP COLUMN IF EXISTS effective_from,
  DROP COLUMN IF EXISTS expires_at,
  DROP COLUMN IF EXISTS current_version_no,
  DROP COLUMN IF EXISTS created_by,
  DROP COLUMN IF EXISTS updated_by,
  DROP COLUMN IF EXISTS reviewed_by,
  DROP COLUMN IF EXISTS reviewed_at,
  DROP COLUMN IF EXISTS published_by,
  DROP COLUMN IF EXISTS published_at,
  DROP COLUMN IF EXISTS updated_at;
```

上述清理会丢失版本与权限元数据，仅在确认不需要时执行，禁止在保留数据卷的生产库上直接执行。

## API 清单

所有知识库管理接口前缀为 `/api/ai/knowledge`，复用 `Authorization: Bearer <token>`；
错误风格沿用 FastAPI：401 未登录、403 无权限、404 不存在、422 参数/流转非法、503 数据库不可用。

| 方法与路径 | 用途 | 权限 |
| --- | --- | --- |
| `GET /documents` | 关键字、状态、部门筛选与分页：`keyword`、`status`、`department`、`page`、`page_size` | `knowledge:view` |
| `POST /documents` | 新建/上传草稿；支持 JSON 正文和 `multipart/form-data` 文件（md/txt/pdf） | `knowledge:manage` |
| `GET /documents/{id}` | 元数据、当前正文、版本摘要、前 50 个切块与最近 50 条审计事件 | `knowledge:view` |
| `PUT /documents/{id}` | 编辑正文/元数据并生成新的草稿版本；支持 multipart 文件替换 | `knowledge:manage` |
| `POST /documents/{id}/submit` | 草稿送审 | `knowledge:manage` |
| `POST /documents/{id}/review` | 审核通过/驳回：`{decision: approved/rejected, comment}` | `knowledge:manage` |
| `POST /documents/{id}/publish` | 发布已通过审核的待审版本 | `knowledge:manage` |
| `POST /documents/{id}/archive` | 归档，保留历史版本 | `knowledge:manage` |
| `GET /documents/{id}/versions` | 版本历史摘要列表 | `knowledge:view` |
| `GET /documents/{id}/chunks` | 指定版本/当前版本切块分页预览：`version_no`、`offset`、`limit` | `knowledge:view` |
| `POST /documents/{id}/rollback` | 回滚到历史版本并生成新版本：`{version_no, reason}` | `knowledge:manage` |
| `POST /documents/{id}/reindex` | 重新切分/重嵌入：可选 `{chunk_size, overlap}`，相同指纹幂等 | `knowledge:manage` |

兼容接口保持不变：

- `POST /api/ai/documents`：仍需 `knowledge:manage`，上传后直接发布。
- `POST /api/ai/search`：可选携带 Bearer 令牌；匿名只看全员文档，登录后按角色/部门过滤。
- `POST /api/ai/chat`：检索来源和 `sources` 事件遵循同一过滤规则；工具调用仍按既有权限矩阵执行。

## 页面入口

- 路由：`/knowledge`，挂载在主布局 `MainLayout` 下，路由标题“知识库管理”。
- 入口：侧边栏分组“知识管理”（仅拥有 `knowledge:view` 或 `knowledge:manage` 的账号可见，管理员始终可见）。
- 页面文件：`apps/web/src/views/knowledge/KnowledgeManagementView.vue`；
  请求封装：`apps/web/src/api/knowledge.ts`。
- 功能：列表搜索、状态徽标、状态/部门筛选与分页；上传/在线新建；编辑生成新版本；
  详情抽屉展示正文、元数据、版本历史、切块预览、审计记录；送审、审核通过/驳回、发布、归档、
  回滚、重建索引；所有管理操作按 `knowledge:manage` 隐藏按钮，接口端仍二次校验。
- 人员管理页补充“所属部门”展示与编辑，供文档按部门限制时匹配；内置角色保护包含 `knowledge-admin`。

## 已知限制

- 部门是自由文本，不由组织架构自动同步；部门改名后需要同步调整文档的 `visibility_departments` 与用户部门。
- 过期由 `expires_at` 实时推导，不设置定时任务改写 `documents.status`；因此数据库直接看状态可能仍是 `published`，
  但管理列表、详情与检索都会按过期处理。
- 仅支持 `all`、`roles`、`departments` 三类范围，不支持文档级逐用户 ACL、切块级权限或部门继承树。
- 编辑已发布文档会立即进入草稿并从检索下线；这是为了保证未审核内容不会继续被问答引用。旧发布版本仍可在版本历史中回滚。
- 历史会话中已保存的助手回答和来源按当时权限生成，权限变更后不会追溯删除旧会话文本；只保证之后的新检索与新 `sources` 不泄露无权文档。
- 归档的 n8n 聊天工作流若恢复使用，其“知识库检索”节点未携带当前用户令牌，只能命中全员可见文档；恢复前需补充 Authorization 透传。
- 迁移前旧文档没有原始正文，只能按现有切块拼接生成第 1 版审计快照；重叠切块会在重建文本中保留重叠内容。
- 重建索引在请求内同步执行，未做后台任务队列；超大文档和远程向量服务耗时取决于部署配置。
- 未提供文档物理删除入口，避免破坏历史版本与审计；如需清理应走受控数据库运维流程。

## 验证记录

验证日期：2026-12-22；本地 PostgreSQL 16 + pgvector，全程未停止或重启运行中的服务。

### AI 单元测试与静态检查

- `apps/ai/.venv\Scripts\python.exe -m ruff check .`：全部通过。
- `apps/ai/.venv\Scripts\python.exe -m pytest -q`：`105 passed, 7 skipped`。7 项跳过均来自
  `tests/test_database.py`（未设置 `AI_RUN_DB_TESTS=1` 的真实数据库验收），本轮改用下方临时数据库
  验证初始化迁移与召回过滤 SQL。
- 新增 `tests/test_knowledge_governance.py` 共 11 项，覆盖状态机合法/非法流转、可见范围与过期判断、
  权限映射与接口权限校验、召回 SQL 双通道过滤、`retrieve_sources` 不泄露受限来源、审核与发布时间记录、
  驳回回草稿、回滚新版本、重建索引幂等及参数变化分支。
- 后台高 CPU 评测占用时既有计时用例 `test_mock_agent_honors_whole_turn_deadline` 曾偶发失败一次，
  空闲环境复跑全量测试通过，与本次知识库改动无关。

### 1A 检索与 mock 评估

- `scripts/run_eval.py --no-write`：`20/20` 通过，成功率 `100.0%`。
- `scripts/rag_eval.py --embedding auto --modes baseline,rewrite,full --no-write`
  （42 份文档 / 49 个片段 / 80 条查询，本机 `bge-m3-cpu` 与本地 `bge-reranker-base-onnx`）：

| 模式 | Recall@3 | Recall@5 | MRR | nDCG@5 |
| --- | --- | --- | --- | --- |
| baseline | 0.9375 | 0.9563 | 0.9213 | 0.9234 |
| rewrite | 0.9437 | 0.9625 | 0.9587 | 0.9441 |
| full | 0.9750 | 0.9938 | 0.9490 | 0.9540 |

  管理员全量上下文结果与 `docs/rag-upgrade.md` 记录的 1A 基准完全一致，无指标倒退。
- `scripts/rag_eval.py --embedding hash --modes baseline,rewrite,rerank,full --no-write`：
  baseline `0.4313 / 0.4313 / 0.4313 / 0.4281`（Recall@3 / Recall@5 / MRR / nDCG@5），
  rewrite `0.7125 / 0.7125 / 0.6917 / 0.6896`，rerank `0.4313 / 0.4313 / 0.4375 / 0.4327`，
  full `0.7125 / 0.7125 / 0.7250 / 0.7143`，与改造前离线基线一致。

### 前端、API 与 Compose

- `pnpm --filter web lint`（`vue-tsc --noEmit`）通过；`pnpm --filter web build` 通过，
  产物包含 `KnowledgeManagementView` 独立 chunk，仅有既有 >500 kB chunk 提示。
- `pnpm --filter api lint`（`tsc --noEmit`）通过；`pnpm --filter api exec nest build` 通过。
- `pnpm --filter api build` 在 `prisma generate` 阶段失败：运行中的 API 占用
  `query_engine-windows.dll.node`，Windows 报 `EPERM` 重命名失败；按要求未停止服务，
  迁移 SQL 改由下方临时数据库验证。
- `docker compose -f docker-compose.yml config --quiet` 与
  `docker compose -f docker-compose.n8n.yml config --quiet` 均通过。

### 迁移幂等与召回过滤临时库验证

- 在本机 PostgreSQL 创建临时数据库 `procure_sync_kb_verify_*`，预置旧版最小
  `users` / `roles` / `role_permissions` 与旧 `ai.documents` / `ai.chunks`
  （不含治理列和版本表），结束前终止连接并删除临时库。
- 连续执行 Prisma 迁移 SQL 两次：`users.department` 仅新增一次；`knowledge-admin` 角色与
  `knowledge:view`、`knowledge:manage` 两条权限保持各一份，无重复、无报错。
- 连续执行 `python -m app.db.init`（`initialize()`）两次：两次均成功且结果一致；旧文档默认迁移为
  `status='published'`、`visibility_scope='all'`，`meta.effective_from` 合法值回填 `effective_from`，
  `meta.department` 回填 `department`，`current_version_no=1`，生成 1 条 `action='migration'` 版本快照
  及对应切块快照。
- 插入 `meta.effective_from='2026-02-31'` 的非法旧日期文档：初始化不报错、`effective_from` 保持空、
  `meta` 原值保留；召回 SQL 与可见性查询仍可正常执行。
- 插入草稿、已过期（`expires_at < now()`）、未生效（`effective_from > now()`）与
  `visibility_scope='roles'` 受限文档后，直接执行生产过滤 SQL：
  普通用户（采购部、`user` 角色）只召回已发布且全员可见的旧文档；管理员（`is_admin=True`）
  额外召回角色受限文档；草稿、过期、未生效文档对所有用户均不可见。
- 未进行真实浏览器交互和运行中服务联调（按要求不重启服务），页面已通过类型检查与生产构建。
