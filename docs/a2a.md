# A2A Agent 互操作闭环

本文记录第 4 阶段 B 的 A2A（Agent2Agent）实现：把现有采购助手以标准 Agent Card 暴露，
允许另一个 Agent 通过 JSON-RPC 委派采购查询任务，并复用当前 LangGraph、工具权限、部门隔离、
确认回执与审计链路；不重写 Agent，也不给外部客户端新增绕权入口。

## 规范版本与选型

| 项目 | 说明 |
| --- | --- |
| 采用版本 | A2A `0.3.0`（官方 release `v0.3.0`） |
| 选择原因 | 0.3.0 使用 `message/send`、`tasks/get`、`tasks/cancel` 与 `submitted/working/input-required/...` 状态字符串，和本阶段任务、现有 JSON-RPC 习惯一致 |
| 官方最新版 | 查询时官方最新 release 为 `v1.0.1`（规范 `1.0.0`），方法改为 PascalCase（如 `SendMessage`）且状态改为 `TASK_STATE_*`；本项目未采用，避免与现有调用方和任务约定不一致 |
| 规范来源 | <https://github.com/a2aproject/A2A/tree/v0.3.0> |

0.3.0 规定 Agent Card 推荐发现路径为 `/.well-known/agent-card.json`；0.2.x 的
`/.well-known/agent.json` 被保留为兼容别名，响应体完全一致。

## 端点

| 项目 | 值 |
| --- | --- |
| Agent Card | `GET /.well-known/agent-card.json`（别名 `GET /.well-known/agent.json`） |
| JSON-RPC | `POST /api/ai/a2a` |
| 直连 AI 服务 | `http://127.0.0.1:8000/api/ai/a2a` |
| 经 Web 同源代理 | `http://127.0.0.1:8080/api/ai/a2a`（Nginx 将 `/api/ai/` 转发到 AI） |
| 传输 | JSON-RPC 2.0 over HTTP；流式方法返回 `text/event-stream` |
| 非 POST 请求 | `GET /api/ai/a2a` 返回 405 与 `Allow: POST` |
| 开关 | `AI_A2A_ENABLED`，默认 `true`；关闭后 Card 与 JSON-RPC 均返回 404 |

Agent Card 允许匿名只读；所有 JSON-RPC 方法都必须携带 `Authorization: Bearer <token>`。

## Agent Card

Card 由 `apps/ai/app/a2a/card.py` 按运行时配置生成，不写死地址：

- `url` 优先使用 `AI_A2A_PUBLIC_BASE_URL`；未配置时按请求的 `X-Forwarded-Proto` /
  `X-Forwarded-Host` / `Host` 生成，反向代理部署应显式设置对外地址。
- `version` 取自 AI 服务的 `AI_VERSION`（默认 `0.1.0`），与健康检查一致。
- `capabilities`：`streaming=true`、`pushNotifications=false`、`stateTransitionHistory=true`。
- `securitySchemes.bearerAuth`：`type=http`、`scheme=bearer`，与 NestJS 登录令牌一致。
- 技能固定为三个，均对应现有 Agent 能力：

| 技能 ID | 名称 | 说明 |
| --- | --- | --- |
| `procurement-policy-qa` | 采购制度问答 | 基于当前账号可见的已发布知识库回答申请、审批、询价、订单、入库、发票与付款制度 |
| `purchase-request-status` | 采购申请状态查询 | 按单号查询阶段、明细、审批记录与金额 |
| `inventory-status` | 库存与安全库存查询 | 查询结存、待入库、安全库存、缺口与建议采购量 |

Card 响应带 `ETag` 与 `Cache-Control: public, max-age=300`；请求 `If-None-Match`
命中时返回 304。

```bash
curl -s http://127.0.0.1:8000/.well-known/agent-card.json
```

## JSON-RPC 方法

| 方法 | 说明 |
| --- | --- |
| `message/send` | 创建任务并启动现有 Agent；`configuration.blocking=true` 时最多等待 `AI_A2A_TASK_TIMEOUT_SECONDS`，超时返回当前状态而不是伪造完成 |
| `message/stream` | 创建任务并立即返回 SSE，推送任务快照、状态更新与产物更新 |
| `tasks/get` | 按 `id` 查询任务，支持 `historyLength` 截取最近消息 |
| `tasks/cancel` | 取消未进入终态的任务；进程内执行协程会同步取消 |
| `tasks/resubscribe` | 对仍在执行的任务重新建立 SSE 订阅，先回放已落库事件 |

未实现的方法返回 `-32601`；`tasks/pushNotificationConfig/*` 未提供，Card 中
`pushNotifications=false`，调用返回 `-32003`。

| 错误码 | 场景 |
| --- | --- |
| `-32700` | 请求体不是合法 JSON |
| `-32600` | 不是单个合法 JSON-RPC 对象，或缺少 `jsonrpc` / `method` / `id` |
| `-32601` | 未知方法 |
| `-32602` | 参数、UUID、`skillId`、消息长度或 Part 类型非法 |
| `-32603` | 服务端执行异常 |
| `-32001` | 任务不存在 |
| `-32002` | 任务已终态、不能取消 |
| `-32003` | 不支持 push notification |
| `-32004` | 不支持的操作（追加消息、终态重新订阅、`input-required` 订阅） |
| `-32005` | 不支持的内容类型（当前为 `file` part） |
| `-32010` | 缺少或无效的 Bearer 登录凭证 |
| `-32011` | 越权访问他人或其他部门任务 |
| `-32012` | A2A 端点未启用 |

### 请求与消息结构

`message/send` 与 `message/stream` 的 `params`：

```json
{
  "message": {
    "kind": "message",
    "role": "user",
    "messageId": "6f1c2b1e-7f6a-4c1e-9d6b-6b3a2f9d8e11",
    "parts": [{ "kind": "text", "text": "抗磨液压油库存还剩多少？" }]
  },
  "metadata": {
    "skillId": "inventory-status",
    "clientName": "采购审批助手 Agent"
  },
  "configuration": { "blocking": false }
}
```

- `message.messageId` 必填；`parts` 支持 `text` 与 `data`，文件（`file`）返回 `-32005`。
- `metadata.skillId` 可选，但必须是 Card 中的技能 ID，未知值返回 `-32602`。
- `configuration.blocking`、`historyLength`、`acceptedOutputModes` 会记录到任务 metadata。
- 当前不支持向已有任务追加消息：带 `message.taskId` 的请求返回 `-32004`；客户端应创建新任务。
- `tasks/get` / `tasks/cancel` / `tasks/resubscribe` 的参数是 `{"id": "<task-uuid>"}`。

### curl 示例

```bash
TOKEN="<NestJS 登录令牌>"
BASE="http://127.0.0.1:8000"

curl -s -X POST "$BASE/api/ai/a2a" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "message/send",
    "params": {
      "message": {
        "kind": "message",
        "role": "user",
        "messageId": "6f1c2b1e-7f6a-4c1e-9d6b-6b3a2f9d8e11",
        "parts": [{ "kind": "text", "text": "抗磨液压油库存还剩多少？" }]
      },
      "metadata": { "skillId": "inventory-status", "clientName": "curl" }
    }
  }'

curl -s -X POST "$BASE/api/ai/a2a" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tasks/get","params":{"id":"<task-uuid>","historyLength":20}}'
```

## 任务状态机

状态与 0.3.0 一致：

```text
submitted -> working -> completed
                    \-> failed
                    \-> input-required -> (Web 确认后新任务) / canceled
submitted/working/input-required -> canceled
```

| 状态 | 含义 |
| --- | --- |
| `submitted` | 任务已创建，后台执行协程尚未开始 |
| `working` | 正在检索知识库、调用模型或业务工具 |
| `input-required` | 写工具已生成待确认草案；A2A 不提供确认方法，需到 Web 界面核对确认 |
| `completed` | Agent 正常结束并产出回答 |
| `failed` | Agent 返回错误、超时或执行异常 |
| `canceled` | 客户端取消成功 |
| `rejected` / `auth-required` / `unknown` | 规范预留状态，当前实现不主动产生 |

`completed`、`failed`、`canceled`、`rejected` 为终态；终态任务不能取消、不能追加消息，
只能 `tasks/get` 查询。任务失败原因写入 `metadata.error`（A2A Task 没有顶层 error 字段）。

## 产物与事件

任务产物（Artifact）均由 Agent 事件落库后生成，`tasks/get` 可复查：

| 产物名 | Part 类型 | 内容 |
| --- | --- | --- |
| `工具结果 · <工具名>` | `data` | `tool/display/status/ok/data/error`；写草案额外带剥离 token 的 `confirmation` |
| `助手回复` | `text` | 本轮最终回答 |
| `知识库来源` | `data` | 已发布、当前账号可见的检索片段与相似度 |
| `执行提示` | `text` | 未配置模型时明确标记 mock 演示模式，以及知识库等降级提示 |

SSE 每帧都是完整 JSON-RPC 结果对象，`result.kind` 为 `task`、`status-update` 或
`artifact-update`。`message/stream` 首帧返回 Task 快照，随后推送状态与产物；
终态 `status-update` 带 `final=true`，服务端发送后关闭连接。空闲 15 秒发送
`: keep-alive` 注释帧，客户端应忽略非 `data:` 行。

```bash
curl -N -X POST "$BASE/api/ai/a2a" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc":"2.0","id":3,"method":"message/stream",
    "params":{
      "message":{"kind":"message","role":"user","messageId":"8a6d1f43-2a7e-4f0b-9d6e-3f5c1b2a7d90",
        "parts":[{"kind":"text","text":"抗磨液压油库存还剩多少？"}]},
      "metadata":{"skillId":"inventory-status"}
    }
  }'
```

`tasks/resubscribe` 只接受仍在执行的任务；终态或 `input-required` 返回 `-32004`，
客户端改用 `tasks/get`。SSE 订阅队列只存在于当前进程，任务事实与事件在数据库，
多实例部署时重新订阅应路由到同一实例，或直接轮询 `tasks/get`。

## 鉴权与权限

- 所有 JSON-RPC 调用都把 Bearer 原样转发给 NestJS `GET /api/auth/session`，失败返回
  HTTP 401 与 JSON-RPC `-32010`；账号被业务服务拒绝返回 403 与 `-32011`。
- 任务执行复用当前用户的 `id`、显示名、角色与部门；知识库检索使用
  `access_context_for_user(user)`，工具调用继续把 Authorization 透传给 NestJS 并按
  `app/tools/permissions.py` 校验权限，不能通过 A2A 绕过。
- 任务默认只有创建者本人可 `tasks/get` / `tasks/cancel`；管理员或持有
  `data:all-departments` 权限的账号可跨账号查看，否则返回 403 `-32011`。
- 任务表只保存用户 ID、显示名、角色与部门，不保存原始 JWT；写草案的一次性确认
  token 会从任务、产物和 SSE 中剥离，避免外部客户端拿到后代替人工确认。
- 工具审计沿用 `ai.tool_audit_logs`，新增 `source='a2a'` 与 `client` 标记；任务本身
  以 `run_id` / `thread_id` 关联 `ai.runs`，可在现有观测页追溯。

## 持久化与迁移

`python -m app.db.init` 幂等新增两张表（重复执行不会丢数据）：

| 表 | 作用 |
| --- | --- |
| `ai.a2a_tasks` | 任务快照：`id/context_id/user_id/user_name/role/department/skill_id/state/status_message/history/artifacts/metadata/error/created_at/updated_at/finished_at` |
| `ai.a2a_task_events` | 可回放事件：`id/task_id/seq/event_kind/payload/created_at`，`seq` 单调递增，`ON DELETE CASCADE` |

索引覆盖 `user_id+created_at`、`context_id+created_at`、`state+updated_at` 与
`task_id+seq`。任务与事件只写 `ai` schema，不加入 Prisma public 业务迁移。

## 双 Agent 演示脚本

`apps/ai/scripts/a2a_demo.py` 模拟“采购审批助手 Agent”作为 A2A 客户端：
读取 Agent Card → 选择 `url` → `message/send` 委派 → 轮询 `tasks/get`（或消费
`message/stream`）→ 打印最终状态与产物。

```bash
cd apps/ai

# 默认离线演示：随机端口启动临时 AI（mock Agent + 内存任务）与假 NestJS 业务，
# 不连接真实数据库、不访问外网，令牌为 demo-token
.venv\Scripts\python scripts/a2a_demo.py

# 改用 SSE
.venv\Scripts\python scripts/a2a_demo.py --stream

# 连接已部署服务，必须提供真实 Bearer 令牌
.venv\Scripts\python scripts/a2a_demo.py \
  --base-url http://127.0.0.1:8000 \
  --token "<登录令牌>" \
  --message "抗磨液压油库存还剩多少？" \
  --skill-id inventory-status
```

离线模式会启动隔离实例，任务 metadata 标记 `model="mock"`，属于明确标注的确定性
演示，不是生产假成功；生产服务在配置 `AI_LLM_API_KEY` 后走真实 Agent，未配置时同样
返回 `model="mock"`，并在任务中附带“执行提示”产物，明确说明未调用外部模型。

## 与 MCP、内部 trace 的关系

- MCP（`/api/ai/mcp`）暴露的是**工具**，面向 Cursor、Claude Desktop 等工具客户端；
  A2A（`/api/ai/a2a`）暴露的是**Agent 任务**，面向另一个 Agent 的委派。
- 两者共用 `ToolRuntime`、权限矩阵、部门隔离、写操作确认和 `ai.tool_audit_logs`；
  A2A 只新增入口标记 `source=a2a`，不复制工具实现。
- A2A 任务保存为 `ai.a2a_tasks`，执行仍写 `ai.runs` / `ai.spans` / 工具审计；
  任务 ID 同时作为 LangGraph `thread_id` 与 `run_id` 的一部分，便于从任务跳回现有观测。

## 限制与未完成项

- 不支持 push notification、扩展 Agent Card（authenticated extended card）和多跳编排。
- 不支持向已有任务追加消息，也不提供 A2A 确认方法；`input-required` 必须到 Web 界面确认。
- 不支持 `file` part 和音视频；只处理 `text` / `data`。
- 实时 SSE 队列仅进程内；跨实例需粘性路由或改用 `tasks/get` 轮询。事件回放只补历史，
  不保证多副本实时一致。
- 未实现任务列表、任务清理/保留策略与网关级限流；生产部署应在反向代理增加速率限制、
  TLS 与访问日志。
- 本轮以 mock Agent 完成端到端委派验收；真实模型、真实数据库跨实例和浏览器客户端
  兼容性仍需在部署环境复测。

## 安全注意事项

- Agent Card 只暴露名称、技能和鉴权方式，不包含内部地址、模型密钥或工具清单细节。
- 调用必须使用 HTTPS（生产）与有效 Bearer；不要把令牌写进任务 metadata、日志或演示脚本参数历史。
- 任务默认按用户隔离，管理员跨账号查看属于审计能力，需配合现有访问控制制度。
- A2A 消息本质是用户输入，仍可能包含提示注入；工具权限、部门过滤与写操作确认是最终
  边界，不能因为来源是“另一个 Agent”而放宽。
- 反向代理必须正确设置并信任 `X-Forwarded-*`，或用 `AI_A2A_PUBLIC_BASE_URL` 固定对外
  地址，避免 Card 暴露内网主机名。
