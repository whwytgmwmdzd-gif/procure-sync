# n8n 采购智能查询助手

> 当前状态（2026-12-22）：聊天链路固定走 Python/LangGraph，`AI_AGENT_BACKEND=python`。n8n 只保留一个已启用的「采购审批待办通知」工作流；下文原生 Agent、Web Bridge 章节仅作历史归档，对应 JSON 已移到 `n8n/workflows/archive/`，不要再导入或启用。

## 审批通知工作流（当前唯一启用）

工作流文件 `n8n/workflows/procure-approval-notify.json`，工作流 ID `procure-approval-notify`，每 30 分钟执行一次：

```text
定时检查待审批
  -> 通知渠道已配置（N8N_NOTIFY_WEBHOOK_URL 非空）
  -> POST /api/auth/login
  -> GET /api/approvals/pending
  -> POST /api/ai/notifications/approvals/filter（X-Bridge-Token）
  -> 只保留尚未通知过的申请并生成摘要
  -> 没有新待审批：结束
  -> POST N8N_NOTIFY_WEBHOOK_URL
  -> 发送成功后 POST /api/ai/notifications/approvals/record
```

- 去重状态存放在 `ai.approval_notifications`，由 AI 服务读写；发送失败不登记，下一轮自动重试，不会每 30 分钟重复提醒同一张申请单。
- `N8N_NOTIFY_CHANNEL=generic`（默认）发送 `{text, markdown, count, items}`；`wecom` / `dingtalk` 发送群机器人 `msgtype=text` 文本消息。
- `N8N_NOTIFY_WEBHOOK_URL` 为空时，工作流在「通知渠道已配置」节点跳过发送，不产生错误。
- 手动验证：在 n8n 编辑器执行「手动执行通知检查」，或按下文命令用 `n8n execute --id=procure-approval-notify` 运行一次。

首次导入或更新工作流时先停 n8n，避免 SQLite 并发写入：

```powershell
docker compose -f docker-compose.n8n.yml stop n8n
docker compose -f docker-compose.n8n.yml run --rm --no-deps --entrypoint /bin/sh n8n -c "n8n import:workflow --input=/workflows/procure-approval-notify.json && n8n publish:workflow --id=procure-approval-notify"
docker compose -f docker-compose.n8n.yml up -d n8n
```

聊天工作流 JSON 保留在 `n8n/workflows/archive/` 仅作参考；n8n 数据卷中对应的旧工作流已取消发布，聊天请求不再经过 n8n。

## 原生 Agent 四工具版本

以下工作流已归档，不再启用。它把工具调用直接画在 n8n 画布上，仅用于回顾系统提示词、模型选择和 Function Calling 的画布形态：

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

该工作流已归档：它曾让 n8n 负责聊天入口和流程编排并复用 FastAPI Agent。当前聊天入口固定在 FastAPI，不再启用该链路。

## 归档运行结构（不再使用）

```text
（已归档）n8n Chat Trigger
  -> NestJS /api/auth/login
  -> FastAPI /api/ai/chat
  -> Agent 调用只读业务工具
  -> 解析 SSE 并回复聊天
```

`docker-compose.n8n.yml` 只创建 n8n 和一个专用 AI 容器。它们通过 `host.docker.internal` 访问宿主机当前运行的 NestJS API 与 PostgreSQL，不创建、不停止也不接管现有数据库容器。

## 配置

在根目录 `.env` 中至少确认以下值：

```dotenv
# 聊天编排固定在 Python；n8n 只负责审批通知
AI_AGENT_BACKEND=python
# 通知工作流调用 AI 去重接口所需的内部桥接密钥
AI_N8N_BRIDGE_TOKEN=请替换为本地随机密钥

# n8n 调用采购系统使用的账号；未填写时沿用 ADMIN_*。
N8N_PROCURE_USERNAME=admin
N8N_PROCURE_PASSWORD=请填写当前账号密码

# 审批通知接收地址；留空时通知工作流跳过发送
N8N_NOTIFY_WEBHOOK_URL=
# generic | wecom | dingtalk
N8N_NOTIFY_CHANNEL=generic

# Docker 容器通过宿主机网关访问本地模型服务，不能填写 127.0.0.1。
N8N_AI_LLM_BASE_URL=http://host.docker.internal:3425/v1
N8N_AI_EMBEDDING_BASE_URL=http://host.docker.internal:11434/v1

```

演示环境可以使用管理员；长期运行建议建立权限受限的专用账号。工作流 JSON 不包含账号、密码或模型密钥。

## 启动和导入

```powershell
docker compose -f docker-compose.n8n.yml up -d
```

浏览器打开 <http://localhost:5678>，首次访问按页面提示创建 n8n 管理账号。聊天工作流已归档，当前只需检查「采购审批待办通知」是否发布。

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

供应商、物料和采购单均已接入受确认保护的通用写操作状态机。具体节点、提示词、
`save_write_draft`、`confirm_write_draft`、`cancel_write_draft` 和验收步骤见
`docs/n8n-ai-write-operations.md`。普通聊天消息不会绕过草稿预览和明确确认直接写库。

## Web 助手使用 n8n 编排

该模式已归档，聊天链路固定使用项目内置的 Python/LangGraph Agent。以下配置仅用于历史回滚参考，当前不要设置 `AI_AGENT_BACKEND=n8n`：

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
  -> n8n AI Agent + 只读查询与通用写草稿 HTTP Request Tool
  -> 当前登录用户的 Bearer Token
  -> NestJS 查询接口或确认后的业务写入接口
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

服务器把主业务 Compose 与 n8n Compose 分开运行时，还需要注意：

- `docker-compose.n8n-server.yml` 会把 n8n 加入主项目的 `procure-sync_default` 网络，主 AI 的 Webhook 地址应写成 `http://procure-sync-n8n:5678/webhook/procure-assistant`。
- 工作流 JSON 中的凭据 ID 与具体 n8n 实例绑定。如果发布时提示 `Postgres account 2`、`ds` 或 `gpt` 不存在，应在当前实例重新选择凭据，或把节点引用改成该实例现有凭据的 ID。
- Compose 会优先使用当前终端里已经导出的同名环境变量。修改 `.env` 后若容器仍读到旧值，先执行 `unset AI_KB_MIN_SIMILARITY`，再重新创建 n8n。
- 服务器暂未配置真实向量服务时会使用 `hash-v1` 向量。该模式相似度整体偏低，服务器默认阈值使用 `0.30`；配置真实 embedding 后可恢复到 `0.45` 或按模型效果调整。

当前桥接工作流已实测完成以下链路：

- `executionId=23` 依次执行 `知识库检索`、`整理知识库上下文`、`采购协同系统智能采购助手`、`整理Web回复` 和 `Respond to Webhook`。
- 问题“采购申请被驳回后怎么修改再提交？”命中 3 个知识库片段，回答使用 `[1]`、`[2]` 标注来源。
- SSE 返回 `thread`、`node`、`sources`、`token` 事件，没有知识库告警或错误事件。

### 流程问题与错别字确认

当前工作流在 `识别写操作入口` 后使用真正的 IF 分流，不再把 Code 节点的第二个输出当成可执行分支：

1. 明确创建、修改或提交采购数据的问题进入 `采购 Agent-DS`，继续使用业务工具和写操作草稿流程。
2. 包含“怎么、如何、流程、步骤、操作方式”等意图且属于采购领域的问题直接进入 `知识库检索`。
3. 常见输入法错别字会先走 `生成流程澄清`，例如“我这么发起询价”会先回复“你是想问‘我怎么发起询价’吗？”，确认后再检索流程。

这样可以保证“怎么发起询价”查询的是采购知识库，而不是被轻量实时数据 Agent 当成不支持写操作来回答。

当前 API 模式的行为边界：

- 必须登录后使用，n8n 会再次调用 `/api/auth/session` 校验当前会话。
- 只读工具开放库存、供应商、物料、采购申请状态和待审批查询。
- `save_write_draft` 支持供应商、物料和采购单创建；先用服务端草稿多轮收集，用户明确确认后才调用事务写入接口。
- `confirm_write_draft` 会再次校验登录身份和当前角色权限；未齐全草稿、普通提问和否定表达都不会写库。
- 本轮只把 n8n 最终回答转换成 `token` 事件，不逐字流式输出；工具调用过程在 n8n 执行记录中查看。
- 开启知识库时会先检索并注入片段，`sources` 事件在最终 `token` 前返回；检索失败时返回非致命 `warning`，不阻断业务工具问答。
- 设置 `AI_AGENT_BACKEND=python` 并重启 `ai` 即可回退原 LangGraph 链路。

## 持久化会话与 n8n 线程

Web 助手现在由 FastAPI 持久化会话，刷新页面、关闭助手或重新登录后可从“历史会话”恢复：

- `ai.sessions` 保存 `user_id`、标题和更新时间；`ai.messages` 保存用户与助手消息、知识库来源和告警。
- `GET /api/ai/conversations` 返回当前账号最近 30 条会话。
- `GET /api/ai/conversations/{id}` 返回指定会话最近 100 条消息。
- `DELETE /api/ai/conversations/{id}` 删除当前账号拥有的会话及其消息。
- 所有历史接口都使用当前 Bearer Token 调用 NestJS `/api/auth/session`，其他账号不能读取或删除会话。

SSE 首次返回的 `thread` 事件现在是数据库会话 UUID。前端后续轮次继续回传同一个 UUID，FastAPI 再把它转换成稳定的 n8n `threadId`。n8n 的 `Postgres Chat Memory` 按 `userId + threadId` 继续同一段模型记忆，因此刷新浏览器后恢复历史会话并提问时，n8n 仍能使用之前的上下文。

点击“新建对话”后，服务端会创建新的 UUID；新会话不会继承旧会话的 n8n 记忆。删除数据库会话只会让该 UUID 不再出现在当前账号历史中，不会直接清理 n8n 自己的 `n8n_chat_histories` 表。一次性写操作确认 Token 不写入历史表，历史中也不会恢复已过期的确认按钮。
