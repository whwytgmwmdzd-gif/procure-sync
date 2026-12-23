# AI 工具平台治理与写操作回执

本文记录第 3 阶段 A 的工具治理、写操作确认执行链路、确认回执工作台与管理接口。
实现沿用既有 LangGraph、SSE、一次性确认 token、NestJS 权限校验和 `ai` schema，
不引入 OpenTelemetry、Langfuse 或新的业务直连数据库。

## 工具目录

当前注册 11 个工具，全部通过 `ToolRuntime` 执行，参数由 Pydantic 生成 JSON Schema：

| 工具 | 类型 | 需确认 | 所需权限 | 说明 |
| --- | --- | --- | --- | --- |
| `get_inventory` | 读 | 否 | `inventory:read` | 查结存、待入库、安全库存与建议申请量 |
| `list_suppliers` | 读 | 否 | `supplier:read` | 查供应商档案与启用状态 |
| `get_purchase_request_status` | 读 | 否 | `purchase_request:read` | 按单号查申请阶段、明细与审批记录 |
| `get_purchase_order_status` | 读 | 否 | `order:read` | 查订单进度、金额与预计到货日期 |
| `get_quotation_comparison` | 读 | 否 | `quotation:read` | 比较报价并返回最低有效价 |
| `get_invoice_status` | 读 | 否 | `invoice:read` | 查发票金额、税额与未付余额 |
| `get_payment_status` | 读 | 否 | `payment:read` | 查付款记录、方式与关联单据 |
| `get_inventory_movements` | 读 | 否 | `inventory:read` | 查最近库存流水 |
| `list_pending_approvals` | 读 | 否 | `approval:read` | 查当前审批人待办 |
| `create_purchase_request_draft` | 写 | 是 | `purchase_request:create` | 生成采购申请草案，确认后创建 |
| `decide_purchase_request` | 写 | 是 | `approval:read` + 动作权限 | 生成审批通过/驳回草案，确认后审批 |

审批工具在生成草案时额外校验：

- `approve` 需要 `approval:approve`，`reject` 需要 `approval:reject`。
- 申请必须处于 `submitted` 状态；申请人不能审批自己的申请；驳回必须填写意见。
- 工具只生成预览与 `_write_payload`，不会在聊天阶段调用审批接口。

## 治理策略

每个工具可独立配置下列策略，管理员在 `/ai/tools` 查看：

| 策略 | 读工具默认 | 写工具默认 | 说明 |
| --- | --- | --- | --- |
| `timeout` | `AI_TOOL_TIMEOUT_SECONDS` | 同左 | 单次执行墙钟上限，仍受整轮 30 秒预算约束 |
| `idempotent` | `true` | `false` | 只读查询可安全重放；写工具不允许自动重试 |
| `max_retries` | `1` | `0` | 仅超时与上游不可用重试，指数退避 |
| `retry_backoff_seconds` | `0.2` | `0` | 重试前等待，仍检查整轮剩余预算 |
| `circuit_failure_threshold` | `3` | `3` | 连续超时/上游失败达到阈值后熔断 |
| `circuit_reset_seconds` | `30` | `60` | 熔断窗口结束后自动允许一次试探 |

运行规则：

1. 参数非法、权限不足、工具被停用、命中熔断都返回结构化 `ok=false`，不触达业务接口。
2. 只读工具只在 `timeout` / `business_unavailable` 时重试；业务 4xx、参数错误、权限错误不重试。
3. 写工具没有自动重试；确认后的写入由 `apply_confirmation` 单次执行。
4. 确认 token、账号归属、当前角色、幂等键、5 次工具 / 8 次模型 / 12 步护栏与 30 秒整轮限制保持不变。
5. 工具被管理员停用后，下一轮注册表不再向模型公开；模型虚构工具名也会被执行层拒绝。

## 写路径与确认流程

两条写工具共用同一套确认与回执链路，不再存在第二套网页写路径：

```text
模型要求写工具
  └─ ToolRuntime 生成草案
       ├─ 校验参数、权限、申请状态与业务规则
       ├─ 签发一次性确认 token
       ├─ 写 ai.tool_receipts（pending_confirmation）
       └─ tool_result.confirmation → LangGraph interrupt
  └─ 用户点击确认
       ├─ POST /api/ai/confirm 原子消费 token
       ├─ 重新读取 /auth/session，按动作二次校验权限
       ├─ 恢复图，apply_confirmation 按工具类型调用 NestJS
       │    ├─ create_purchase_request_draft → POST /purchase-requests
       │    └─ decide_purchase_request → POST /purchase-requests/{id}/approve|reject
       └─ 回执写成功 / 失败 / 未知，并记录确认人、时间、角色
```

重复与未知结果：

- 同一 token 第二次确认返回 `confirmation_expired`，不会重复写入。
- 创建请求继续带 `idempotencyKey`；审批确认前先查同一幂等键的成功回执，已成功则直接返回原结果。
- 超时、5xx 或连接中断不当作失败；回执标记 `unknown`，`stop_reason=write_unknown`，用户需到业务列表核对。
- 取消确认将回执标记为 `cancelled`，不写业务表。

## 确认回执三态

`ai.tool_receipts` 记录每次写操作的生命周期：

| 状态 | 含义 |
| --- | --- |
| `pending_confirmation` | 已生成草案并签发确认 token，等待用户确认 |
| `succeeded` | 业务接口明确成功，`result`、`result_ref` 已落库 |
| `failed` | 业务明确拒绝或参数/权限错误，`error` 已落库 |
| `unknown` | 超时、5xx 或连接中断，结果不可判定，等待人工核对 |
| `cancelled` | 用户取消，未调用业务写接口 |
| `expired` | 确认凭证已失效或恢复时已过期 |

确认人字段包括 `confirmed_by`、`confirmed_by_name`、`confirmed_role`、`confirmed_at`。
结果未知回执可由管理员在 `/ai/tools` 的“确认回执”页执行“核对为成功”或“标记为失败”二选一处置，
写入 `resolution`、`resolved_by`、`resolved_by_name`、`resolved_at`、`resolution_note`；
已处置回执再次提交返回 409，不覆盖原留痕。

## 数据表与初始化

| 表 | 作用 |
| --- | --- |
| `ai.tool_receipts` | 写操作确认回执、三态结果、确认人与人工处置审计；幂等键唯一 |
| `ai.tool_settings` | 管理员工具启停状态；缺少行等价于启用 |

`python -m app.db.init` 幂等创建上述表与索引，不参与 Prisma 迁移。初始化脚本连续执行两次结果一致；
已在临时 PostgreSQL 16 + pgvector 库验证 `tool_receipts`、`tool_settings` 与五个索引创建成功。

健康检查 `/api/ai/health` 读取两张新表；缺表时数据库状态为 `degraded`，聊天与只读工具仍可按既有降级方式运行。

## 管理 API

所有接口复用 `Authorization: Bearer <token>`，并要求 `role=admin`；普通账号返回 403。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /api/ai/tools` | 工具清单：名称、描述、参数 schema、读写类型、权限、确认要求、治理策略与启用状态 |
| `PUT /api/ai/tools/{name}` | 启用/停用工具：`{enabled: true|false}`；下一轮请求生效 |
| `GET /api/ai/tool-receipts` | 回执分页查询：`status`、`tool_name`、`user_id`、`from`、`to`、`page`、`page_size` |
| `GET /api/ai/tool-receipts/{id}` | 回执详情：参数摘要、预览、结果/错误、确认人与处置记录 |
| `POST /api/ai/tool-receipts/{id}/resolve` | 未知回执人工处置：`{resolution: succeeded|failed, note}` |

## 页面入口

- 路由：`/ai/tools`，页面 `apps/web/src/views/tools/ToolCenterView.vue`。
- 导航：后台“系统管理”分组，仅管理员可见；路由守卫同样要求管理员。
- “工具目录”页签：展示工具、读写类型、权限、超时/重试/熔断、确认要求与启用开关；详情抽屉展示用途、参数 Schema 与治理策略。
- “确认回执”页签：按状态、写入工具、确认人、日期筛选；详情抽屉展示确认人、角色、时间、参数摘要、预览、三态结果、错误、业务单号、`run_id`/`thread_id` 与幂等键；`unknown` 回执可人工处置并留痕。

## 旧版写草稿收口

n8n 时代的 `/api/ai/write-drafts/*` 多轮写草稿接口默认下线：

- 请求仍需 `X-Bridge-Token`；校验通过后若 `AI_LEGACY_WRITE_DRAFTS_ENABLED=false`（默认）返回 410。
- 接口代码与 `ai.write_drafts` 状态机保留，仅供迁移排障时显式开启；不再作为网页或主 Agent 的写路径。
- 主 Agent 的创建申请与审批写入统一走一次性确认 token → `apply_confirmation` → 回执，避免两套写路径并存。

## 局限与未完成

- 工具开关是进程内缓存 + 数据库持久化，多实例部署时其他实例在下次读取前可能短暂保留旧状态；重启后以数据库为准。
- 熔断器与重试计数在进程内，不跨实例共享；实例重启后重新累计。
- 回执只覆盖写工具；只读工具继续写 `ai.tool_traces`，不生成确认回执。
- 人工处置只允许 `unknown → succeeded/failed`；不支持把已成功或已失败回执再次改判。
- 审批幂等键没有写入 NestJS 业务表；当前依赖确认 token 单次消费与 AI 回执幂等键预检，跨实例并发重复审批仍由 NestJS 状态机拒绝。
- 尚未提供回执导出、按天清理、告警推送与 OTel/Langfuse 接入；生产保留期需另行配置。
- 管理页只做了类型检查与生产构建，尚未在真实管理员浏览器会话中逐项点验；真实模型审批链路需部署后联调。
