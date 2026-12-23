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
- 第三方对接：飞书群机器人 webhook（采购申请提交、审批通过/驳回自动推送卡片）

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

审批人员可使用独立账号，设置 `APPROVER_USERNAME`、`APPROVER_PASSWORD` 与 `APPROVER_DISPLAY_NAME` 后重新执行 `pnpm --filter api db:seed`。种子只在首次创建时写入密码，不覆盖已有账号密码。申请人使用各自账号保存和提交申请；审批员或管理员处理他人提交的待办，禁止审批本人申请。驳回须填写意见，申请人修改原单后重新提交，保留此前审批记录。登录会话由服务端保存，8 小时失效，退出时立即撤销。

### 3. 启动数据库

先执行 `docker compose up -d postgres` 启动 PostgreSQL，再执行 `pnpm db:migrate` 应用迁移，最后执行 `pnpm --filter api db:seed` 创建初始管理员及已配置的审批员。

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
| `APPROVER_USERNAME` / `APPROVER_PASSWORD` / `APPROVER_DISPLAY_NAME` | 空 / 空 / `采购审批员` | 可选的独立审批员账号；配置后需重新执行数据库种子 |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `procure` / `procure` / `procure_sync` | Compose 中 PostgreSQL 初始化参数 |
| `POSTGRES_PORT` | `5432` | 宿主机映射的 PostgreSQL 端口 |
| `API_PORT` / `WEB_PORT` | `3000` / `8080` | Compose 中 API 与 Web 的宿主机端口 |
| `VITE_API_BASE_URL` | `/api` | 前端请求前缀 |
| `FEISHU_WEBHOOK_URL` | 空 | 飞书群机器人 webhook，留空则不发送通知 |
| `FEISHU_SIGN_SECRET` | 空 | 飞书机器人签名校验密钥，飞书开启签名校验时必填 |
| `WEB_BASE_URL` | `http://localhost:8080` | 飞书通知卡片里的系统跳转地址 |

### 飞书机器人配置

1. 在飞书群中添加“自定义机器人”，复制 webhook 地址。
2. 在机器人“安全设置”中开启“签名校验”，复制签名密钥。
3. 本地开发写入 `apps/api/.env`；Docker Compose 部署写入根目录 `.env`：

```dotenv
FEISHU_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/你的机器人标识
FEISHU_SIGN_SECRET=你的签名校验密钥
WEB_BASE_URL=http://你的系统地址:8080
```

4. 重启 API 后，提交采购申请、审批通过或驳回时会自动推送卡片。不要提交包含真实 webhook 和密钥的 `.env`。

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

初始迁移已包含 `users`、`roles`、`suppliers`、`materials`、`purchase_requests`、`purchase_request_items`、`approval_records`、`stock_movements` 八张表；知识库治理迁移为 `users` 补充可空部门列，并幂等创建内置 `knowledge-admin` 角色及 `knowledge:view` / `knowledge:manage` 权限。

## 已实现范围与后续工作

### 独立首页与管理后台

登录后默认进入「采购协同中心」`/`，首页不显示后台侧栏。点击右上角「进入管理后台」进入 `/admin`（转到 `/dashboard`），管理后台顶栏可返回首页；已有业务地址保持可用，旧 `/operations` 转到首页。普通账号显示欢迎与业务入口，经营数据及 CSV 导出仅管理员及具备审批查看权限的审批/审计角色可用。

首页提供真实数据驱动的 Three.js 库存示意、ECharts 趋势与订单分布、供应商排行、库存/逾期到货提醒及审批轨迹。图形不是实测库位，具体统计口径、限制和项目演示步骤见 `docs/portfolio-guide.md`。

- `GET /api/dashboard/operations?days=7`：经营快照；趋势窗口支持 7、30、90 天，北京时间自然日补零。
- `GET /api/dashboard/operations/export?days=7`：会话鉴权 CSV 导出，含公式注入防护。
- 库存页支持入库、出库、盘点增减调整；操作人由服务端会话取得，出库与负调整不能造成负库存，盘点调整须填写原因。新建物料可设置安全库存。
- 可视化引擎异步分包，后台标签暂停轮询；图表与三维组件在卸载时释放资源。

当前已实现 7 阶段的基础闭环：申请提交与审批、询价、多家报价与比价、订单生成、确认入库、发票登记、付款登记，数据均落 PostgreSQL。

配套能力：

- 工作台：一次请求聚合 7 阶段数量、金额汇总、申请状态分布、近 7 天趋势与最近申请（`GET /api/dashboard/summary`）。
- 审批中心：真实待审批列表（`GET /api/approvals/pending`）、审批历史（`GET /api/approvals/records`），支持通过/驳回并回写状态。
- 人员与权限：系统管理 → 人员管理支持按“业务模块 → 具体按钮”配置角色权限；内置系统管理员、采购主管、采购审批人、部门负责人、采购专员、仓库管理员、应付会计、出纳、财务主管 / 审计、主数据管理员与普通员工共 11 个角色。
- 飞书通知：申请提交与审批结果推送 interactive 卡片，支持自定义机器人签名校验；webhook 未配置时静默跳过，发送失败只记日志，不阻塞业务事务。
- 前端视觉：统一主题变量、可收起分组侧边栏、卡片式工作台与状态可视化。

后续需要继续补齐：

- 审批中心：按组织与金额维护多级审批矩阵；当前采用独立审批员/管理员共享单级审批池
- 供应商与物料：编辑、停用、准入流程及已有物料安全库存阈值编辑
- 采购申请：撤回、修改、附件与更完整的明细校验
- 订单与库存：订单变更、退货、真实库位管理及完整盘点单据流程
- 发票与付款：付款审批、发票核销与对账

## AI 服务与助手入口

新增 `apps/ai`（Python 3.11+ / FastAPI / Pydantic v2 / LangGraph），提供 `/api/ai/health`、流式 `/chat`、历史会话、文档上传 `/documents`、向量检索 `/search` 和知识库治理接口 `/api/ai/knowledge/*`。采购协同中心与后台右下角均可打开 AI 助手，支持多轮、增量输出、工具调用、写操作确认、停止生成和刷新后恢复历史；现有采购流程与权限规则不变。管理后台新增 `/knowledge`“知识库管理”入口，支持文档状态流转、编辑版本、审核发布、归档、回滚、重建索引及按角色/部门控制检索可见范围；新增 `/ai/tools`“AI 工具与回执”管理员入口，展示工具参数与治理策略、启停工具，并查看采购申请创建与审批的确认回执、三态结果和未知结果人工处置。

本地先在根目录创建 `.env`，执行 `docker compose up -d postgres` 准备支持 pgvector 的 PostgreSQL 16。随后执行：

```powershell
cd apps/ai
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m app.db.init
.venv\Scripts\python -m app
```

Linux/macOS 将 `.venv\Scripts\python` 换成 `.venv/bin/python`。根目录 `pnpm dev` 仍只启动 Web/API，AI 独立运行。数据库初始化可重复执行，只新增 `ai` schema 下的文档、确认和调用日志表；LangGraph 检查点表在 AI 服务启动时幂等创建。所有 AI 表都不参与 Prisma 的 public 业务表迁移。

在 `.env` 配置 `AI_LLM_BASE_URL`、`AI_LLM_API_KEY`、`AI_LLM_MODEL` 后可真实对话，`AI_LLM_PROVIDER` 默认 `openai_compat`；无 Key 仍能启动并进入明确标记的演示模式。`AI_AGENT_MAX_MODEL_CALLS` / `AI_AGENT_MAX_STEPS` 默认 8 / 12，`AI_HANDOFF_AMOUNT_THRESHOLD` 默认 50000，达到阈值或出现缺价、重复物料、异常数量时提示转人工复核。`AI_EMBEDDING_BASE_URL`、`AI_EMBEDDING_API_KEY`、`AI_EMBEDDING_MODEL` 全空时采用仅供联调的本地哈希向量，填写真实接口时需三项齐全。`AI_EMBEDDING_DIM` 默认 1024，`AI_KB_TOP_K` / `AI_KB_MIN_SIMILARITY` 默认 3 / 0.45；`AI_DATABASE_URL` 优先，否则复用 `DATABASE_URL`。`AI_CHUNK_SIZE` / `AI_CHUNK_OVERLAP` 默认 800 / 120 字符。聊天默认检索知识库并返回引用来源，可用 `use_knowledge_base=false` 关闭。每轮历史默认保留最近 16 条且不超过 12000 字符，更早轮次压缩成摘要，`AI_CHAT_*` 可调；完整配置、接口 curl、表结构及限制见 [apps/ai/README.md](apps/ai/README.md)。

本地前端直接请求 `http://localhost:8000`，可在 `apps/web/.env` 设置 `VITE_AI_BASE_URL`；Vue 不经过 NestJS 转发 AI，工具再由 FastAPI 带当前 `Authorization` 回调 NestJS。`GET /api/ai/conversations`、`GET/DELETE /api/ai/conversations/{id}` 只在登录后返回当前账号的历史，会话 UUID 同时作为 LangGraph 检查点的 thread 标识。跨域部署相应配置 `AI_CORS_ORIGINS`。Compose 执行 `docker compose up --build -d` 会启动 AI 并初始化表，默认端口 8000，Web 构建默认通过 Nginx `/api/ai/` 同源转发 SSE。更改 `VITE_AI_BASE_URL` 后需重建 Web 镜像；已有数据库更新为 pgvector 镜像前应备份并保留数据卷。

聊天链路固定使用 Python/LangGraph（`AI_AGENT_BACKEND=python`）。n8n 只保留一个已启用的「采购审批待办通知」工作流：每 30 分钟查询待审批，通过 `ai.approval_notifications` 去重后发送到 `N8N_NOTIFY_WEBHOOK_URL`；原聊天工作流已归档到 `n8n/workflows/archive/`，不再参与对话。配置和手动验证命令见 [docs/n8n.md](docs/n8n.md)。

知识库文档已接入生命周期、不可变版本快照、审计事件、检索阶段权限过滤和管理页面；状态机、权限矩阵、迁移/回滚与已知限制见 [docs/kb-governance.md](docs/kb-governance.md)。LangGraph 负责编排、状态和人工确认恢复，检查点只写 `ai` schema；采购数据仍只能通过 NestJS HTTP 接口读取。图结构、状态字段、检查点表、`interrupt/resume` 和未完成项见 [docs/langgraph-agent.md](docs/langgraph-agent.md)。工具超时/重试/熔断、写操作确认执行、`ai.tool_receipts` 三态回执、管理 API 与页面入口见 [docs/tool-platform.md](docs/tool-platform.md)。A2A `0.3.0` Agent Card、JSON-RPC 任务委派、SSE、权限复用与双 Agent 演示见 [docs/a2a.md](docs/a2a.md)。

长期语义记忆与转人工升级见 [docs/runtime-memory-handoff.md](docs/runtime-memory-handoff.md)：`ai.user_memories` / `ai.memory_settings` 按用户隔离偏好与供应商事实，每轮按相似度注入；`ai.handoffs` 与 LangGraph `interrupt` 挂起等待人工，客服在「系统管理 → 转人工处理」提交回复后从检查点恢复并写回会话历史。

### 双账号验收

1. 用申请账号保存草稿并提交。切换到独立审批员账号，在「审批中心 → 待我审批」核对事由、明细、金额。申请账号不能审批自己的单据。
2. 填写意见并驳回。用原申请账号打开「物料申请 → 修改重提」，修改明细后提交。审批员再次通过后，在审批记录中可找到两次处理意见；申请单号保持不变。
3. 从已通过的申请发起并发送询价，登记报价、选标、生成订单。订单须先确认，再入库。按订单剩余可开票金额登记发票，按发票未付余额登记付款；部分付款不会结清整个订单。
