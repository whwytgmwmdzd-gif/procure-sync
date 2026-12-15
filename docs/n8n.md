# n8n 采购智能查询助手

## 原生 Agent 四工具版本

当前推荐使用工作流 `采购助手 · 原生 Agent 编排版`。它把工具调用直接画在 n8n 画布上，便于演示系统提示词、模型选择和 Function Calling：

```text
收到聊天消息
  -> 登录采购系统
  -> 采购协同系统智能采购助手
       -> OpenAI Chat Model
       -> Postgres Chat Memory
       -> get_inventory
       -> list_suppliers
       -> get_purchase_request_status
       -> list_pending_approvals
  -> 整理聊天回复
```

四个业务工具均为 `HTTP Request Tool`，请求地址使用 `PROCURE_API_BASE_URL`，并透传登录节点返回的 `accessToken`。不要把这四个工具改回单个 FastAPI Agent 请求，否则 n8n 画布只能看到一次 HTTP 调用，无法展示具体 Function Call。

如果演示入口是 Vue 的 AI 助手，并需要同时展示知识库引用，请使用下文 `Web 助手使用 n8n 编排` 中的桥接工作流。该工作流在 Agent 前增加知识库检索和上下文注入，最终仍返回现有 SSE 协议。

### Docker 地址与回复节点

- `Postgres Chat Memory` 的凭据必须指向 `host.docker.internal:5432`，数据库、用户和端口从根目录 `.env` 的 `DATABASE_URL` 读取。容器内填写 `localhost` 或 `127.0.0.1` 会连接容器自身并报 `ECONNREFUSED`。
- `整理聊天回复` 必须使用 JavaScript，不能用 `Python (Native)`。当前 n8n 镜像没有 Python 3，执行时会出现 `Python runner unavailable: Python 3 is missing from this system`。
- 回复节点统一输出 `{" output": "..." }`；Chat Trigger 的 `When Last Node Finishes` 只会把该字段作为聊天回复。
- n8n Compose 不负责启动 NestJS API。聊天测试前应确保宿主机 `http://localhost:3000/api/health` 返回 `status=ok`，否则登录节点会报连接被拒绝。

JavaScript 回复节点示例：

```javascript
// 将 AI Agent 的结果规范化成聊天窗口要求的 output 字段。
const output =
  $json.output ??
  $json.text ??
  $json.content ??
  '本轮没有收到可展示的回复，请检查 Agent 执行日志。'

return { json: { output: String(output) } }
```

### 已验证结果

- 登录节点成功取得 `accessToken`。
- Postgres 记忆节点通过 `host.docker.internal` 连接宿主机数据库。
- 问题“查询库存预警情况”实际触发 `get_inventory`，工具返回库存数据后由模型生成 Markdown 表格。
- 最后一步 `整理聊天回复` 使用 JavaScript 执行成功，聊天窗口收到 3 种低于安全库存的物料结果。
- 工作流已发布；后续修改工具或提示词后重新运行聊天测试并再次发布。

该工作流让 n8n 负责聊天入口和流程编排，复用项目现有 FastAPI Agent。库存、采购申请、审批待办、权限矩阵和知识库检索仍由项目服务负责，避免在 n8n 中维护第二套业务规则。

## 运行结构

```text
n8n Chat Trigger
  -> NestJS /api/auth/login
  -> FastAPI /api/ai/chat
  -> Agent 调用只读业务工具
  -> 解析 SSE 并回复聊天
```

`docker-compose.n8n.yml` 只创建 n8n 和一个专用 AI 容器。它们通过 `host.docker.internal` 访问宿主机当前运行的 NestJS API 与 PostgreSQL，不创建、不停止也不接管现有数据库容器。

## 配置

在根目录 `.env` 中至少确认以下值：

```dotenv
# n8n 调用采购系统使用的账号；未填写时沿用 ADMIN_*。
N8N_PROCURE_USERNAME=admin
N8N_PROCURE_PASSWORD=请填写当前账号密码

# Docker 容器通过宿主机网关访问本地模型服务，不能填写 127.0.0.1。
N8N_AI_LLM_BASE_URL=http://host.docker.internal:3425/v1
N8N_AI_EMBEDDING_BASE_URL=http://host.docker.internal:11434/v1

```

演示环境可以使用管理员；长期运行建议建立权限受限的专用账号。工作流 JSON 不包含账号、密码或模型密钥。

## 启动和导入

```powershell
docker compose -f docker-compose.n8n.yml up -d --build
docker compose -f docker-compose.n8n.yml run --rm n8n import:workflow --input=/workflows/procure-assistant.json
```

浏览器打开 <http://localhost:5678>，首次访问按页面提示创建 n8n 管理账号。进入“采购智能查询助手”后可以直接在编辑器底部聊天框测试；确认运行正常后再发布工作流。

n8n 管理账号只用于登录 n8n 编辑器，与采购系统的 `N8N_PROCURE_USERNAME` / `N8N_PROCURE_PASSWORD` 不是同一套账号。首次 Owner 邮箱和密码由部署人员在页面中设置，不写入 Compose 或仓库。

如果重复执行导入命令，n8n 可能产生同名副本；已有工作流时不要重复导入。

## 验收问题

依次测试：

1. `查询抗磨液压油的库存和安全库存。`
2. `查询采购申请 <真实单号> 的当前状态。`
3. `列出我当前的待审批申请。`

检查执行记录中的三个边界：

- 登录失败时流程应在“登录采购系统”停止，不产生虚假回答。
- 普通账号查询待审批时应返回无权限，不能绕过 NestJS 校验。
- AI 或 API 不可用时应显示明确错误，不根据常识编造业务数据。

## 常用命令

```powershell
# 查看状态与日志
docker compose -f docker-compose.n8n.yml ps
docker compose -f docker-compose.n8n.yml logs -f n8n procure-sync-ai-n8n

# 停止服务但保留 n8n 数据
docker compose -f docker-compose.n8n.yml down

# 连同 n8n 本地工作流和账号数据一起删除，具有破坏性，确认不再需要后再执行
docker compose -f docker-compose.n8n.yml down -v
```

n8n 数据及首次启动自动生成的加密密钥保存在 Docker 卷 `procure-sync-n8n_n8n_data` 中，迁移时应完整备份该卷。不要把真实 `.env` 提交到 Git。

本机已有 `procure-sync-ai:latest` 时可以使用 `docker compose -f docker-compose.n8n.yml up -d --no-build --pull never` 复用镜像依赖；AI 源码通过只读挂载读取当前工作区。首次部署到其他机器仍需执行正常构建命令。

当前流程只开放查询能力。即使 Agent 建议生成采购申请，也不会在 n8n 中调用确认接口，避免聊天消息直接产生业务写入。

## Web 助手使用 n8n 编排

Web AI 助手默认仍使用项目内置的 Python/LangGraph Agent。需要演示 n8n 原生 Agent 与 Function Calling 时，在根目录 `.env` 中切换：

```dotenv
AI_AGENT_BACKEND=n8n
AI_N8N_WEBHOOK_URL=http://host.docker.internal:5678/webhook/procure-assistant
AI_N8N_BRIDGE_TOKEN=请替换为本地随机密钥
N8N_AI_PORT=8001
N8N_AI_EMBEDDING_BASE_URL=http://host.docker.internal:11434/v1
# 主 AI 与 n8n 专用 AI 访问同一向量模型时，显式使用相同向量空间标识
AI_EMBEDDING_IDENTITY=openai:http://127.0.0.1:11434/v1:bge-m3-cpu:1024
```

同一份 `AI_N8N_BRIDGE_TOKEN` 会作为 n8n 的 `N8N_BRIDGE_SECRET` 注入。该密钥只用于 FastAPI 内部调用，不应写入前端或提交到 Git；部署到公网前必须重新生成。

`AI_EMBEDDING_IDENTITY` 只在两个容器访问同一模型、但容器内可见的访问地址不同时使用。若该值与已入库文档的 `embedding_provider` 不一致，检索会正常返回空结果，看起来像“知识库未接入”。示例中的地址和模型名应按实际向量服务修改。

调用链路如下：

```text
Vue AI 助手
  -> FastAPI /api/ai/chat
  -> n8n Webhook /webhook/procure-assistant
  -> 校验桥接密钥与登录状态
  -> FastAPI /api/ai/search
  -> 按 AI_KB_MIN_SIMILARITY 和 AI_KB_TOP_K 过滤片段
  -> 将编号片段注入 Agent 用户消息
  -> n8n AI Agent + 四个 HTTP Request Tool
  -> 当前登录用户的 Bearer Token
  -> NestJS 只读业务接口
  -> FastAPI 还原 sources、warning 与 token SSE 事件
  -> Vue AI 助手
```

启动并导入工作流：

```powershell
# n8n 和主业务服务分别启动
docker compose -f docker-compose.n8n.yml up -d --no-build --pull never
docker compose up -d --build ai

# 已有的本地 n8n 数据卷中导入桥接工作流
docker compose -f docker-compose.n8n.yml exec -T n8n `
  n8n import:workflow --input=/workflows/procure-assistant-webhook.json
docker compose -f docker-compose.n8n.yml exec -T n8n `
  n8n publish:workflow --id=procure-assistant-webhook
```

导入后仍需在 n8n 编辑器中确认 `OpenAI Chat Model` 和 `Postgres Chat Memory` 使用当前环境的凭据。工作流不保存模型密钥或业务 Token。

当前桥接工作流已实测完成以下链路：

- `executionId=23` 依次执行 `知识库检索`、`整理知识库上下文`、`采购协同系统智能采购助手`、`整理Web回复` 和 `Respond to Webhook`。
- 问题“采购申请被驳回后怎么修改再提交？”命中 3 个知识库片段，回答使用 `[1]`、`[2]` 标注来源。
- SSE 返回 `thread`、`node`、`sources`、`token` 事件，没有知识库告警或错误事件。

当前 API 模式的行为边界：

- 必须登录后使用，n8n 会再次调用 `/api/auth/session` 校验当前会话。
- 只开放库存、供应商、采购申请状态和待审批四个只读工具。
- 本轮只把 n8n 最终回答转换成 `token` 事件，不逐字流式输出；工具调用过程在 n8n 执行记录中查看。
- 开启知识库时会先检索并注入片段，`sources` 事件在最终 `token` 前返回；检索失败时返回非致命 `warning`，不阻断业务工具问答。
- 设置 `AI_AGENT_BACKEND=python` 并重启 `ai` 即可回退原 LangGraph 链路。
