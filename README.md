# 采购协同管理系统（procure-sync）

矿山/企业内部的采购协同系统，覆盖供应商、物料、采购申请、审批、订单与库存。

- 前端：`apps/web`（Vue 3 + Vite + TypeScript + Element Plus）
- 后端：`apps/api`（NestJS + TypeScript + Prisma + PostgreSQL）
- 部署：Docker Compose（web / api / postgres）

## 技术栈

- 包管理：pnpm workspace（`apps/*`、`packages/*`）
- 前端：Vue 3、Vite、TypeScript、Element Plus、Pinia、Vue Router、Axios
- 后端：NestJS、TypeScript、Prisma、PostgreSQL
- 共享类型：`@procure-sync/shared`（仅编译期 DTO）
- 容器：Docker Compose（postgres / api / web，web 由 Nginx 托管）

## 目录结构

```
procure-sync/
  apps/
    web/                 前端应用
      src/api/           Axios 实例、拦截器与接口封装
      src/layouts/       主布局（侧边栏 + 顶栏）
      src/router/        路由表与登录守卫
      src/stores/        Pinia 状态
      src/views/         登录页、工作台、404 与采购流程各阶段页面
    api/                 后端应用
      prisma/            schema 与初始迁移
      src/health/        健康检查（GET /api/health）
      src/modules/       auth、users、suppliers、materials 等业务模块
      src/prisma/        PrismaService 全局模块
  packages/
    shared/              前后端共享 DTO 类型
  docker-compose.yml     postgres / api / web 编排
  pnpm-workspace.yaml    工作区声明
  .env.example           环境变量样例
```

## 采购流程

系统按 7 个阶段组织，工作台提供流程入口，各页面提供基础操作按钮：

1. **物料申请**：新建申请、添加物料明细、提交、审批通过/驳回、发起询价。
2. **询价单**：从已审批申请生成询价单、发送询价、关闭询价、查看报价。
3. **供应商报价**：录入多家供应商报价、最低价提示、选中/淘汰报价、生成订单。
4. **采购订单**：确认订单、采购入库、跳转登记发票。
5. **采购入库**：订单入库自动生成库存流水，也可手工入库登记。
6. **采购发票**：按已入库订单登记发票，跳转付款。
7. **付款录入**：按发票登记付款，付款完成后回写发票与订单状态。

## 环境要求

- Node.js >= 20（推荐 22 LTS）
- pnpm >= 9（仓库声明 `pnpm@11.27.1`，可用 `corepack enable` 对齐）
- PostgreSQL 16（本地或 Docker）

网络受限时可使用镜像：npm 配置为 `https://registry.npmmirror.com`（已写入 `.npmrc`），git 操作可追加 `-c http.proxy=http://127.0.0.1:7890`。

## 本地启动

### 1. 安装依赖

在项目根目录执行 `pnpm install`。

### 2. 准备环境变量

不要提交 `.env`。在项目根目录按终端选择一条命令：

- Windows PowerShell：`Copy-Item .env.example apps/api/.env`
- Windows cmd：`copy .env.example apps\api\.env`
- Linux / macOS：`cp .env.example apps/api/.env`

如不使用 Docker，请把 `apps/api/.env` 中的 `DATABASE_URL` 指向本机 PostgreSQL。

初始管理员账号由 `prisma/seed.ts` 创建，默认值为：

- 账号：`admin`
- 密码：`Admin@123456`

可通过 `apps/api/.env` 中的 `ADMIN_USERNAME`、`ADMIN_PASSWORD`、`ADMIN_DISPLAY_NAME` 覆盖；已存在的用户不会重置密码。

### 3. 启动数据库

先执行 `docker compose up -d postgres` 启动 PostgreSQL，再执行 `pnpm db:migrate` 应用迁移，最后执行 `pnpm db:seed` 创建初始管理员。

### 4. 启动前后端

执行 `pnpm dev`。

- 前端：http://localhost:5173
- 后端：http://localhost:3000/api
- 健康检查：http://localhost:3000/api/health

前后端也可分开启动：`pnpm --filter api dev`、`pnpm --filter web dev`。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://procure:procure@localhost:5432/procure_sync?schema=public` | Prisma 数据库连接串 |
| `PORT` | `3000` | API 监听端口 |
| `JWT_SECRET` | `change-me-in-production` | JWT 密钥，部署前必须修改 |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `procure` / `procure` / `procure_sync` | Compose 中 PostgreSQL 初始化参数 |
| `POSTGRES_PORT` | `5432` | 宿主机映射的 PostgreSQL 端口 |
| `API_PORT` / `WEB_PORT` | `3000` / `8080` | Compose 中 API 与 Web 的宿主机端口 |
| `VITE_API_BASE_URL` | `/api` | 前端请求前缀 |

## Docker Compose 启动

先复制 Compose 环境变量样例：

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

```bash
# Linux / macOS
cp .env.example .env
```

然后启动全部服务：

```bash
docker compose up --build -d
```

- Web：http://localhost:8080
- API：http://localhost:3000/api
- API 容器启动时会先执行 `prisma migrate deploy` 与 `prisma db seed`，再启动服务；已存在的管理员不会重置密码。
- 仅校验配置：`docker compose config`

## 构建与检查

```bash
pnpm install
pnpm --filter web build
pnpm --filter api build
pnpm lint
pnpm build
```

## 数据库迁移

```bash
pnpm --filter api db:migrate        # 应用已有迁移
pnpm --filter api db:migrate:dev    # 开发环境生成新迁移
pnpm --filter api db:studio         # 打开 Prisma Studio
```

初始迁移已包含 `users`、`roles`、`suppliers`、`materials`、`purchase_requests`、`purchase_request_items`、`approval_records`、`stock_movements` 八张表。

## 已实现范围与后续工作

当前已实现 7 阶段的基础闭环：申请提交与审批、询价、多家报价与比价、订单生成、确认入库、发票登记、付款登记，数据均落 PostgreSQL。

后续需要继续补齐：

- 认证与权限：JWT 校验、刷新令牌、接口鉴权与角色权限
- 审批中心：多级审批流配置、待办列表与审批记录页面
- 供应商与物料：编辑、停用、准入流程、安全库存预警
- 采购申请：撤回、修改、附件与更完整的明细校验
- 订单与库存：订单变更、退货、出库、库存结存与盘点
- 发票与付款：部分付款、付款审批、发票核销与对账

## AI 服务与助手入口

新增 `apps/ai`（Python 3.11+ / FastAPI / Pydantic v2），提供 `/api/ai/health`、流式 `/chat`、文档上传 `/documents` 和向量检索 `/search`。采购协同中心与后台右下角均可打开 AI 助手，支持多轮、增量输出和停止生成；现有采购流程与权限规则不变。

本地先在根目录创建 `.env`，执行 `docker compose up -d postgres` 准备支持 pgvector 的 PostgreSQL 16。随后执行：

```powershell
cd apps/ai
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m app.db.init
.venv\Scripts\python -m app
```

Linux/macOS 将 `.venv\Scripts\python` 换成 `.venv/bin/python`。根目录 `pnpm dev` 仍只启动 Web/API，AI 独立运行。数据库初始化可重复执行，只新增 `ai.documents`、`ai.chunks`、`ai.sessions`、`ai.messages`，不参与 Prisma 的 public 业务表迁移。

在 `.env` 配置 `AI_LLM_BASE_URL`、`AI_LLM_API_KEY`、`AI_LLM_MODEL` 后可真实对话；无 Key 仍能启动，聊天返回明确错误帧。`AI_EMBEDDING_BASE_URL`、`AI_EMBEDDING_API_KEY`、`AI_EMBEDDING_MODEL` 全空时采用仅供联调的本地哈希向量，填写真实接口时需三项齐全。`AI_EMBEDDING_DIM` 默认 1024；`AI_DATABASE_URL` 优先，否则复用 `DATABASE_URL`。`AI_CHUNK_SIZE` / `AI_CHUNK_OVERLAP` 默认 800 / 120 字符。完整配置、接口 curl、表结构及限制见 [apps/ai/README.md](apps/ai/README.md)。

本地前端默认请求 `http://localhost:8000`，可在 `apps/web/.env` 设置 `VITE_AI_BASE_URL`；跨域部署相应配置 `AI_CORS_ORIGINS`。Compose 执行 `docker compose up --build -d` 会启动 AI 并初始化表，默认端口 8000，Web 构建默认通过 Nginx `/api/ai/` 同源转发 SSE。更改 `VITE_AI_BASE_URL` 后需重建 Web 镜像；已有数据库更新为 pgvector 镜像前应备份并保留数据卷。

AI 当前为内网开发骨架，尚未接入业务会话与文档权限；聊天不自动查询业务或注入检索内容。后续需要 RAG 灌库与更新策略、Agent 工具、权限与评估，业务工具只能通过 NestJS HTTP 接口获取数据。
