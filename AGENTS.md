# AGENTS.md

本文件约定本仓库的协作规范，所有参与者（人类与 AI）都应遵守。

## 注释规范

- 注释统一使用中文，保持简洁、准确，说明“为什么”而不是重复代码字面意思。
- 所有新增的方法、函数、组件、接口字段、数据属性必须补充注释。
- 公共类型与 DTO 字段使用文档注释，便于编辑器悬停查看。
- 避免无意义注释（如 `// 设置值`），避免大段被注释掉的死代码。

## 目录约定

```
apps/web            Vue 3 前端（页面、路由、状态、请求封装）
apps/api            NestJS 后端（模块、控制器、服务、Prisma）
apps/api/prisma     数据库 schema 与迁移脚本
packages/shared     前后端共享的 DTO 类型（仅类型，不含运行时代码）
```

- 前端页面放在 `apps/web/src/views/<模块>/`，路由集中在 `apps/web/src/router/index.ts`。
- 前端请求统一走 `apps/web/src/api`，不要在组件里直接创建 Axios 实例。
- 后端按业务域拆分模块，每个模块包含 `controller`、`service`、`dto`。
- 后端所有接口统一使用 `/api` 前缀；数据库表名使用 snake_case。
- 跨端共享的数据结构优先放到 `packages/shared`，不要在前后端各写一份。

## 编码约定

### AI 服务约定

- `apps/ai` 使用 Python 3.11+、FastAPI 与 Pydantic v2，依赖维护在 `pyproject.toml`；提交信息沿用现有中文规范。
- `app/routers` 只处理路由与校验，`app/services` 负责模型、文档与业务 HTTP 调用，`app/db` 只访问 `ai` schema，`app/schemas` 存放 Pydantic 契约；测试位于 `tests`。
- Python 新增类、函数、方法和数据属性均补充简洁中文注释；接口字段使用 `Field(description=...)` 说明用途。
- AI 业务数据只能通过 `apps/api` HTTP 获取，不得直接读写 public 业务表；未来工具须转发当前用户凭据，由业务服务检查权限。
- 向量维度、模型与提供方必须一致；哈希向量只用于开发，配置真实提供方后不得静默降级；AI 建表由 `python -m app.db.init` 执行，不加入 Prisma 迁移。
- 不提交 `.env`、`.venv`、`__pycache__` 与本地模型密钥；验证至少运行 `ruff check apps/ai` 和 AI 测试。

- 前端使用 Vue 3 `<script setup lang="ts">` + Composition API。
- 后端使用 NestJS 依赖注入，业务逻辑放在 service，controller 只做参数与路由。
- 文件与目录使用 kebab-case，类使用 PascalCase，变量与函数使用 camelCase。
- 终端与文件统一使用 UTF-8 编码，避免中文注释乱码。

## 提交信息格式

提交信息统一使用 `type: 中文描述`，type 取以下值：

| type | 说明 |
| --- | --- |
| feat | 新功能 |
| fix | 缺陷修复 |
| refactor | 重构 |
| chore | 构建、依赖、配置等杂项 |
| docs | 文档 |
| test | 测试 |
| style | 格式调整（不影响逻辑） |

示例：`feat: 新增供应商列表接口`、`chore: 初始化前后端骨架`。

## 模块开发记录

每完成一个模块，必须在本节追加三行记录，缺一不可：

1. `任务拆分：` 说明该模块如何拆成可验证的小步骤。
2. `AI 生成：` 说明 AI 实际产出的文件、代码或配置。
3. `审查修改：` 说明人工/AI 复核了什么、发现并修正了哪些问题。

记录要求：

- 只记录已完成并通过构建/校验的模块，未验证的内容标注“待验证”。
- 记录要写真实结果，不写“已完成”之类的空话。
- 模块顺序与开发顺序保持一致，便于回溯。

### 记录模板

```
### <模块名称>
- 任务拆分：
- AI 生成：
- 审查修改：
```

### 工作区与共享类型
- 任务拆分：先确定 pnpm workspace 边界，再定义前后端共享 DTO，最后补根级脚本。
- AI 生成：`package.json`、`pnpm-workspace.yaml`、`.npmrc`、`tsconfig.base.json` 与 `packages/shared` 类型文件。
- 审查修改：pnpm 11 默认拦截依赖构建脚本，改为在 `pnpm-workspace.yaml` 中用 `allowBuilds` 显式放行 Prisma、NestJS 与 esbuild。

### Web 前端骨架
- 任务拆分：按路由、布局、请求封装、状态管理、占位页面五层拆分，最后做类型检查与生产构建。
- AI 生成：Vite 配置、登录页、主布局、404、7 个业务占位页、Axios 拦截器与 Pinia 用户状态。
- 审查修改：发现请求封装漏导入 `ElMessage`，已改为显式导入；构建通过，Element Plus 全量引入导致主包约 948 kB，暂作为骨架接受。

### API 基础与健康检查
- 任务拆分：先装配 ConfigModule 与 PrismaModule，再实现健康检查，最后接入全局 `/api` 前缀与参数校验。
- AI 生成：`main.ts`、`app.module.ts`、`PrismaService`、`HealthController` 与 `HealthService`。
- 审查修改：Prisma 不在启动时强制连接，避免数据库不可用导致进程崩溃；健康检查改为返回 `degraded/down`，实测数据库正常时返回 `ok/up`。

### 认证 auth
- 任务拆分：先保留登录路由与 DTO，再接入数据库用户查询、bcrypt 密码校验与初始管理员种子，最后联调前端登录。
- AI 生成：`auth.service.ts` 的数据库校验逻辑、`prisma/seed.ts`、`ADMIN_*` 环境变量与前端真实登录调用。
- 审查修改：前端响应封装原先只支持 `{ code, data }`，补充原始数据兼容；种子使用 upsert，已存在的管理员不重置密码，避免重复启动覆盖密码。

### 用户 users
- 任务拆分：按列表、详情、创建三个路由占位，服务只返回空分页或占位对象。
- AI 生成：用户控制器、服务、创建 DTO 与模块声明，DTO 使用 class-validator 校验。
- 审查修改：保持返回结构与共享 `UserDto`、`PageResult` 一致；详情路由抛出“待实现”，避免返回假数据。

### 供应商 suppliers
- 任务拆分：按档案列表、详情、创建拆分，字段覆盖编码、名称、联系人、联系方式与状态。
- AI 生成：供应商控制器、服务、创建 DTO 与模块声明。
- 审查修改：邮箱字段增加格式校验，状态限制为 `enabled/disabled`，启动日志确认路由已注册。

### 物料 materials
- 任务拆分：按主数据列表、详情、创建拆分，补充规格、单位、分类与安全库存字段。
- AI 生成：物料控制器、服务、创建 DTO 与模块声明。
- 审查修改：安全库存限制为非负数，返回结构与共享 `MaterialDto` 对齐，暂不写入数据库。

### 采购申请 purchase-requests
- 任务拆分：拆成申请主体与明细两层 DTO，再提供列表、详情、创建路由。
- AI 生成：嵌套明细 DTO、申请控制器、服务与模块声明，启用 `ValidateNested` 校验。
- 审查修改：创建结果固定为 `draft` 且金额为 0，明确未计算明细金额、未生成真实单号。

### 审批 approvals
- 任务拆分：只保留待办列表与创建审批记录两个路由。
- AI 生成：审批控制器、服务、创建 DTO 与模块声明。
- 审查修改：审批动作与步骤增加基础校验，创建结果仅为占位记录，未联动采购申请状态。

### 订单 orders
- 任务拆分：按订单列表、详情、创建拆分，保留供应商与采购申请关联字段。
- AI 生成：订单控制器、服务、创建 DTO 与模块声明。
- 审查修改：订单号与金额使用固定占位值，避免让调用方误以为已完成金额计算或单号生成。

### 库存 inventory
- 任务拆分：只保留库存流水查询与创建两个路由，暂不做结存计算。
- AI 生成：库存控制器、服务、流水 DTO 与模块声明，流水类型限制为 `IN/OUT/ADJUST`。
- 审查修改：接口路径统一为 `/api/inventory/movements`，创建结果仅回显入参，未写入 `stock_movements` 表。

### 采购流程 7 阶段
- 任务拆分：按物料申请→询价→报价→订单→入库→发票→付款拆成 7 个状态节点，再分别补数据模型、接口、页面按钮与端到端验证。
- AI 生成：`rfqs`、`quotations`、`purchase_orders`、`purchase_invoices`、`payments` 表与迁移，对应 NestJS 模块，以及前端 7 个阶段页面、工作台流程卡片和菜单路由。
- 审查修改：实测完整链路发现并修复订单 JSON 类型、种子脚本提前 return 导致示例数据不生成、容器内 `ts-node` 路径等问题；最终接口链路跑通，订单/发票/付款状态均为 `paid`。

### Prisma 与 Docker 交付
- 任务拆分：先生成 Prisma schema，再用 `migrate diff` 产出初始 SQL，最后补 Compose、Dockerfile、Nginx 与文档。
- AI 生成：8 张表的 schema 与迁移、`docker-compose.yml`、前后端 Dockerfile、`nginx.conf`、`.env.example`、README 与 AGENTS。
- 审查修改：迁移文件首次写入带 BOM 导致 PostgreSQL 报错，已去掉 BOM 并实测 8 张表创建成功；补 `.dockerignore`，运行阶段改用 `node_modules/.bin/prisma`；镜像是构建因 Docker Hub 认证超时未完成，Compose 配置校验已通过。

### AI 服务与助手浮层
- 任务拆分：先接入独立 FastAPI 与 ai schema，再实现 SSE、多轮对话和文档向量检索，最后挂载前端浮层并验收本地、容器及真实数据库。
- AI 生成：`apps/ai` 配置、四接口、向量提供方、文档处理、幂等初始化与 13 项测试；Web AI 请求及浮层、Nginx SSE 代理、Compose 与 pgvector 构建配置、启动文档和验收记录。
- 审查修改：修复 Windows 事件循环、容器配置路径和高重叠切片内存边界；13 项测试、md/txt/pdf 上传检索、四表七索引、前后端构建、lint、ruff、Compose 配置与 AI 容器启动通过，首页/后台浮层和手机无溢出通过；真实模型及完整 PostgreSQL 镜像构建待验证，具体边界见 `apps/ai/VERIFICATION.md`。
