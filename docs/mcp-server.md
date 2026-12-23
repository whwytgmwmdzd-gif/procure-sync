# MCP Server 工具平台

本文记录第 4 阶段 A 的 MCP Server：把现有 AI 工具注册表通过 Streamable HTTP 暴露给
Cursor、Claude Desktop、n8n 等 MCP 客户端。实现复用 3A 的工具注册表、权限矩阵、一次性确认
token、确认回执与全量审计，以及 3B 的部门行级隔离；不重写工具实现，也不绕过人工确认。

## 端点与传输

| 项目 | 值 |
| --- | --- |
| 端点 | `POST /api/ai/mcp` |
| 直连 AI 服务 | `http://127.0.0.1:8000/api/ai/mcp` |
| 经 Web 同源代理 | `http://127.0.0.1:8080/api/ai/mcp`（Nginx 将 `/api/ai/` 转发到 AI） |
| 传输 | MCP Streamable HTTP，请求与响应使用 `application/json` |
| 会话头 | `Mcp-Session-Id`，由 `initialize` 响应返回，后续请求必须回传 |
| 版本头 | `MCP-Protocol-Version`，后续请求可回传，服务端会校验 |
| 通知 | `notifications/*` 返回 HTTP 202，无 JSON-RPC 响应体 |
| 服务端主动流 | `GET /api/ai/mcp` 返回 405，本阶段不提供服务端 SSE 通知 |
| 结束会话 | `DELETE /api/ai/mcp`，返回 204 |

`initialize` 之外的请求如果没有有效 `Mcp-Session-Id`，返回 HTTP 404 与 JSON-RPC
`-32003`，客户端应重新执行 `initialize`。会话只保存在进程内，默认空闲 1800 秒过期，
最多保留 256 个；多实例部署需要粘性会话或允许客户端重新初始化。

## 协议版本

| 项目 | 说明 |
| --- | --- |
| 主支持版本 | `2025-06-18` |
| 兼容版本 | `2025-03-26`（同样使用 Streamable HTTP） |
| 旧版 HTTP+SSE | 不支持 `2024-11-05` 传输；客户端请求旧版本时服务端返回主支持版本，由客户端决定是否继续 |
| 实现方式 | 手写 JSON-RPC 2.0 协议层；当前环境未安装官方 MCP Python SDK，避免新增运行时依赖 |

初始化时会按客户端 `protocolVersion` 协商：请求值在支持列表内则原样返回，否则返回
`2025-06-18`。服务端 `capabilities.tools.listChanged=false`，不发送工具列表变更通知。

## 方法清单

| 方法 | 类型 | 说明 |
| --- | --- | --- |
| `initialize` | 请求 | 协商版本、初始化会话、返回服务信息与工具能力 |
| `notifications/initialized` | 通知 | 客户端确认初始化完成，HTTP 202 |
| `notifications/cancelled` | 通知 | 接受但暂不实现取消语义，HTTP 202 |
| `ping` | 请求 | 返回空对象 |
| `tools/list` | 请求 | 返回当前账号可见且未被管理员停用的工具、描述、inputSchema 与 annotations |
| `tools/call` | 请求 | 执行只读工具，或生成/确认写工具草案，返回 `content/isError/structuredContent` |

未注册的方法（包括 `resources/list`、`prompts/list`）返回 `-32601`；非法参数返回
`-32602`；非法 JSON 或非单个 JSON-RPC 对象返回 `-32700` / `-32600`。

## 鉴权与会话

所有 MCP 请求，包括 `initialize`、通知与 `DELETE`，都必须携带：

```http
Authorization: Bearer <NestJS 登录令牌>
```

服务端沿用现有鉴权方式，把该 Bearer 原样转发给 NestJS `GET /api/auth/session` 解析当前用户、
角色、部门和按钮权限。未认证返回 HTTP 401、`WWW-Authenticate: Bearer` 与 JSON-RPC
`-32001`；账号无权使用 MCP 返回 403。

会话绑定当前 `user_id` 与登录凭据 SHA-256 摘要，不保存原始 Bearer。后续请求必须继续使用同一
登录令牌；更换令牌或账号需要重新 `initialize`。MCP 会话 ID 由 32 字节随机串生成，客户端应
像保护 Bearer 一样保护它。

浏览器请求还会校验 `Origin`：默认沿用 `AI_CORS_ORIGINS`，可通过
`AI_MCP_ALLOWED_ORIGINS` 单独收紧；桌面客户端通常不带 Origin，直接放行。
CORS 已放行并暴露 `Mcp-Session-Id` 与 `MCP-Protocol-Version`，浏览器型 MCP 客户端
还需把自身来源加入 `AI_MCP_ALLOWED_ORIGINS` 或 `AI_CORS_ORIGINS`。

## 工具清单

`tools/list` 直接由 `app/tools/registry.py` 生成，参数 schema 复用 Pydantic 的
`model_json_schema()`，不维护第二份手写 schema。当前暴露 11 个工具：

| 工具 | 类型 | 确认 | 所需权限 | 说明 |
| --- | --- | --- | --- | --- |
| `get_inventory` | 读 | 否 | `inventory:read` | 查结存、待入库、安全库存与建议采购量 |
| `list_suppliers` | 读 | 否 | `supplier:read` | 查供应商档案与状态 |
| `get_purchase_request_status` | 读 | 否 | `purchase_request:read` | 按单号查申请阶段、明细与审批 |
| `get_purchase_order_status` | 读 | 否 | `order:read` | 查订单进度、金额与预计到货 |
| `get_quotation_comparison` | 读 | 否 | `quotation:read` | 比较报价并返回最低有效价 |
| `get_invoice_status` | 读 | 否 | `invoice:read` | 查发票金额、税额与未付余额 |
| `get_payment_status` | 读 | 否 | `payment:read` | 查付款记录与关联单据 |
| `get_inventory_movements` | 读 | 否 | `inventory:read` | 查最近库存流水 |
| `list_pending_approvals` | 读 | 否 | `approval:read` | 查当前审批人待办 |
| `create_purchase_request_draft` | 写 | 是 | `purchase_request:create` | 生成采购申请草案，确认后创建 |
| `decide_purchase_request` | 写 | 是 | `approval:read` + 动作权限 | 生成审批通过/驳回草案，确认后审批 |

工具会按当前用户权限过滤；管理员停用某工具后，该工具从 `tools/list` 消失，直接
`tools/call` 也会被运行时拒绝并写审计。

## 只读工具调用

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "get_inventory",
    "arguments": { "material_name": "抗磨液压油" }
  }
}
```

成功结果：

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "content": [{ "type": "text", "text": "工具执行成功。\n{...}" }],
    "isError": false,
    "structuredContent": { "tool": "get_inventory", "status": "ok", "data": { "items": [] } }
  }
}
```

工具参数错误、业务拒绝、跨部门越权、超时等执行期错误返回 `isError=true`，并在
`structuredContent.error` 中保留稳定错误码；协议层错误（未知方法、未知工具、非法
arguments）使用 JSON-RPC `error`。

## 写工具确认流程

写工具沿用 3A 的一次性确认链路，不在 MCP 侧新增第二套写路径：

1. 首次 `tools/call` 只生成草案，不调用业务写接口。返回
   `structuredContent.status=pending_confirmation`、`confirmation.token`、
   `expires_at`、`ttl_seconds`、`draft`、`receipt_id`，`isError=false`。
2. 用户或客户端核对 `draft` 后，再次调用同一工具，把 token 放在
   `arguments.confirmation_token`。该字段是 MCP 层保留扩展，不属于原工具参数。
3. 服务端先 `inspect` 校验 token 归属、工具名与有效期，确认匹配后才原子消费；
   然后重新读取 NestJS 会话、复核工具权限与启用状态，复用网页确认写入链路执行。
4. 执行结果写入 `ai.tool_receipts` 与 `ai.tool_audit_logs`，返回业务单号或结构化错误。

示例：

```json
{
  "jsonrpc": "2.0",
  "id": 6,
  "method": "tools/call",
  "params": {
    "name": "create_purchase_request_draft",
    "arguments": { "confirmation_token": "<首次返回的 token>" }
  }
}
```

拒绝规则：

- 他人 token：`confirmation_forbidden`，不消费 token。
- token 与工具名不匹配：`confirmation_forbidden`，不消费 token。
- 重复使用、已过期或已被并发消费：`confirmation_expired`。
- 确认时权限被撤销、工具被停用、业务部门越权：确认后失败，回执标记 `failed` 或
  `forbidden`，不执行写入。
- token 默认有效期 `AI_CONFIRM_TTL_SECONDS=300`，单次消费；失败不会自动重试写入。

## 审计与数据范围

每次 MCP `tools/call` 都经现有 `ToolRuntime` 执行，因此自动获得：

- 参数校验、权限二次校验、工具停用与熔断；
- `ai.tool_traces` 调用耗时与状态；
- `ai.tool_audit_logs` 全量审计，新增字段：
  - `source='mcp'` 区分网页助手（`chat`）；
  - `client` 记录初始化时的 `clientInfo.name/version`；
  - `user_id`、`user_name`、`role`、`department`、`tool_name`、脱敏参数与结果摘要；
  - `confirmation_required/status`、`confirmed_by`、`confirmed_role`、
    `confirmed_department`、`confirmed_at`；
  - `run_id/trace_id`、`receipt_id`、`source_scope`、`allowed/deny_reason`。

写工具首次草案审计的 `action=tool_call`、状态 `pending_confirmation`；二次确认审计的
`action=confirm_write`；确认成功记录确认人，重复/过期确认记录拒绝原因。审计写入失败由
`safe_record_audit` 捕获，只记服务端日志，不影响 MCP 返回与业务写入。

部门隔离不由 AI 服务重写：MCP 工具始终把当前用户 Bearer 透传给 NestJS，列表、单条、
写入与审批继续执行 3B 的 `departmentWhere` / 归属二次校验。跨部门账号需要
`data:all-departments`；普通账号跨部门调用返回 403，并在 MCP 结果中表现为
`isError=true`。

管理员可通过 `GET /api/ai/audit-logs` 与详情接口查看 `source/client`。当前管理页沿用
原审计列，未新增来源列；需要核对 MCP 调用时可按 `source=mcp` 直接查询数据库或 API 详情。

## 客户端配置示例

### Cursor

在项目 `.cursor/mcp.json` 或用户级 MCP 配置中加入 Streamable HTTP 服务：

```json
{
  "mcpServers": {
    "procure-sync": {
      "url": "http://127.0.0.1:8000/api/ai/mcp",
      "headers": {
        "Authorization": "Bearer <NestJS 登录令牌>"
      }
    }
  }
}
```

不要把 token 提交到仓库；使用本机环境变量或 Cursor 的密钥管理能力替换。

### Claude Desktop

支持远程 Connector 的版本可在“设置 → Connectors → 添加自定义连接器”中填写：

```text
URL: http://127.0.0.1:8000/api/ai/mcp
Header: Authorization: Bearer <NestJS 登录令牌>
```

仅支持 stdio 的版本可用 `mcp-remote` 桥接（需要本机 Node.js）：

```json
{
  "mcpServers": {
    "procure-sync": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "http://127.0.0.1:8000/api/ai/mcp",
        "--header",
        "Authorization: Bearer ${PROCURE_MCP_TOKEN}"
      ]
    }
  }
}
```

### n8n

在 n8n 的 MCP Client Tool 节点中选择 Streamable HTTP：

```text
Endpoint: http://ai:8000/api/ai/mcp   # 主 Compose 内部地址
或：      http://host.docker.internal:8000/api/ai/mcp
Header:   Authorization: Bearer {{$json.accessToken}}
```

工具可按名称选择 `get_inventory`、`list_suppliers` 等；写工具需要先取得草案，再由后续
节点把 `confirmation_token` 传回同一工具。n8n 侧仍需为每个用户透传其真实 Bearer，
不要使用固定管理员 token 代替。

### curl / 通用 JSON-RPC 客户端

```bash
# 1. 初始化并记录 Mcp-Session-Id
curl -i http://127.0.0.1:8000/api/ai/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1.0"}}}'

# 2. 发送 initialized 通知
curl -i http://127.0.0.1:8000/api/ai/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Mcp-Session-Id: $SESSION" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'

# 3. 列出工具
curl http://127.0.0.1:8000/api/ai/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Mcp-Session-Id: $SESSION" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
```

## 演示脚本

脚本：`apps/ai/scripts/mcp_demo.py`

### mock 模式（默认，不触碰真实数据）

```powershell
cd apps/ai
.venv\Scripts\python.exe scripts/mcp_demo.py
```

脚本会在后台启动一个临时 mock 业务服务与一个临时 MCP 实例，自动分配端口，执行：

`initialize → notifications/initialized → tools/list → get_inventory → list_suppliers →
create_purchase_request_draft → 确认执行 → 重放 token`。

输出包含工具数量、只读结果、草案、确认结果、重放拒绝、mock 业务实际写入次数和审计摘要。
默认不连接真实数据库、不调用真实 NestJS、不污染业务数据。

### live 模式（连接已运行的 AI 与 NestJS）

```powershell
cd apps/ai
# 方式一：已有登录 token
.venv\Scripts\python.exe scripts/mcp_demo.py --mode live `
  --base-url http://127.0.0.1:8000/api/ai/mcp --token "<token>"

# 方式二：用账号密码换取 token，不把密码写入脚本
.venv\Scripts\python.exe scripts/mcp_demo.py --mode live `
  --username admin --password "<密码>"

# 确认草案无误后才允许真实写入
.venv\Scripts\python.exe scripts/mcp_demo.py --mode live --token "<token>" --confirm-write
```

live 模式默认只执行到待确认草案，不会写业务表。获取 token 可调用：

```bash
curl http://localhost:3000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<密码>"}'
```

响应中的 `accessToken` 即 MCP 的 Bearer。不要把真实密码或 token 写入仓库、脚本参数历史
或文档。

## 配置

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AI_MCP_ENABLED` | `false` | MCP 总开关；关闭时端点返回 404 与 `-32004` |
| `AI_MCP_SESSION_TTL_SECONDS` | `1800` | 会话空闲过期时间 |
| `AI_MCP_MAX_SESSIONS` | `256` | 进程内会话上限，超出淘汰最久未使用 |
| `AI_MCP_ALLOWED_ORIGINS` | 空 | 浏览器 Origin 白名单；空时沿用 `AI_CORS_ORIGINS` |

默认关闭是安全策略：MCP 会扩大工具调用入口，部署方确认网络边界、TLS、账号和审计后，
再显式设置 `AI_MCP_ENABLED=true` 并重启 AI 服务。升级数据库后需在 AI 服务目录执行一次
`python -m app.db.init`，为 `ai.tool_audit_logs` 增量添加 `source/client` 列与索引。

## 与 1A / 3A / 3B 的关系

- **1A RAG 升级**：查询改写、精排、检索评测与知识库治理不通过 MCP 暴露；本阶段只暴露
  业务工具，不新增 resources/prompts，避免把知识文档权限与向量检索混入工具协议。
- **3A 工具平台**：MCP 的 `tools/list` 直接读取注册表；`tools/call` 复用
  `ToolRuntime`、权限矩阵、确认 token、`ai.tool_receipts` 与治理策略。
- **3B 部门隔离与审计**：所有业务读写继续透传 Bearer，由 NestJS 执行部门行级规则；
  MCP 调用在原有审计表上增加 `source=mcp` 与客户端字段。

## 验收结果

本机 mock 演示（临时端口，不连接真实数据库）实测：

- `initialize` 协商版本 `2025-06-18`，返回 `Mcp-Session-Id`；
- `tools/list` 返回 11 个工具；
- `get_inventory` 返回抗磨液压油结存 3 桶、安全库存 10 桶；
- `list_suppliers` 返回 1 家启用供应商；
- 写工具首次调用返回 `pending_confirmation`，mock 业务写入次数为 0；
- 携带 token 二次调用返回 `PR-MCP-DEMO-001`，mock 业务写入次数为 1；
- 重放同一 token 返回 `confirmation_expired`，写入次数仍为 1；
- 内存审计 5 条全部 `source=mcp`，包含 `tool_call`、`confirm_write`、
  `confirmed_by=demo-admin` 与 `run_id`；
- `completed` 结论：`ok=true`、`audit_ok=true`，脚本退出码 0。

完整测试与静态检查结果记录在 [VERIFICATION.md](../apps/ai/VERIFICATION.md) 与提交说明中。

## 限制与未完成

- 不做 stdio 传输、resources、prompts、sampling、roots、elicitation 与服务端主动 SSE
  通知；`GET` 明确返回 405。
- 不做 OAuth / 动态客户端注册；鉴权完全依赖现有 Bearer 登录令牌。
- 会话与工具熔断状态在进程内，多实例部署需要粘性会话；重启后客户端重新初始化。
- 不提供工具执行进度流、取消正在执行的 Python 工具或 MCP 级速率限制。
- `confirmation_token` 是 MCP 层保留参数，不在原工具 Pydantic 参数中；`tools/list`
  会为写工具补充该可选字段并说明用途。
- 当前只在 mock 临时实例完成全链路；未重启运行中的 8000 AI 服务，真实 MCP 客户端
  （Cursor / Claude Desktop）连接与真实写库确认需部署后在受控环境验收。
- 管理页暂未新增 `source/client` 展示列，管理员可通过审计 API 详情查看。

## 安全注意事项

1. 默认保持 `AI_MCP_ENABLED=false`；只在受控内网或 HTTPS 反向代理后开启。
2. 不要把 Bearer、`Mcp-Session-Id` 或确认 token 放在 URL、日志、截图或仓库配置中。
3. MCP 会话 ID 等同会话凭据，客户端配置与进程内存都应按敏感信息保护。
4. 为 MCP 客户端使用独立、最小权限账号；管理员 token 只用于调试，不写入长期配置。
5. 写工具必须先核对草案再确认；确认 token 单次有效，不能当作可重试的普通请求。
6. 审计表按现有保留策略至少保留 180 天；MCP 入口的越权与确认拒绝同样需要追溯。
7. 跨部门访问依赖 NestJS，禁止在 MCP 侧新增直连业务库或任意 URL 工具。
