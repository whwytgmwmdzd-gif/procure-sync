# 部门行级权限与 AI 工具审计

本文记录第 3 阶段 B 的部门维度、业务单据行级隔离、全量 AI 工具调用审计、管理接口与页面入口。
实现沿用现有 NestJS 权限校验、Prisma 业务模型、FastAPI/NestJS 鉴权透传与 Vue 管理端，
不重写业务页面，不引入 OpenTelemetry 或 Langfuse。

## 部门模型

- 部门是 `users.department` 上的自由文本，不做组织架构同步；写入前统一 `trim()`，空白值归入默认部门 `未分配部门`。
- 迁移后 `users.department` 为 `NOT NULL DEFAULT '未分配部门'`；历史空白账号统一归入默认部门，不放开可见范围。
- 核心业务单据增加必填 `department`：`suppliers`、`purchase_requests`、`stock_movements`、`rfqs`、`quotations`、`purchase_orders`、`purchase_invoices`、`payments`。
- 物料（`materials`）、角色、系统配置属于全局主数据，不按部门隔离；物料在业务单据中被引用时，单据本身的部门归属决定行级可见性。
- 仓库当前没有独立的“合同”模型，合同类信息落在采购订单与发票/付款链路中，因此按订单链路统一隔离。

## 可见范围与角色矩阵

行级判断在应用层统一由 `apps/api/src/common/auth/department-scope.ts` 完成：

| 判断 | 规则 |
| --- | --- |
| 是否跨部门 | `role === 'admin'` 或角色权限包含 `data:all-departments` |
| 列表范围 | 跨部门账号不加部门条件；其余账号附加 `department = effectiveDepartment(user)` |
| 单条归属 | 跨部门账号直接放行；其余账号要求记录 `department` 与账号有效部门完全一致 |
| 越权错误 | 抛出 403 `当前账号无权访问其他部门的<资源名>`，与“记录不存在”区分 |
| 写入归属 | 普通账号只能写本部门；跨部门账号可显式指定部门，未指定时沿用原记录或当前账号部门 |

| 角色/权限 | 列表与详情范围 | 写入与审批范围 | 说明 |
| --- | --- | --- | --- |
| `admin` | 全公司 | 全公司，可指定归属部门 | 管理员始终跨部门，无需额外勾选权限 |
| 拥有 `data:all-departments` 的角色 | 全公司 | 全公司，可指定归属部门 | 迁移默认授予 `approver`，并为存在的 `purchase-approver`、`finance-auditor`、`buyer` 补授权 |
| `department-head`（部门负责人） | 本部门 | 本部门；审批待办仅本部门且排除本人申请 | 权限目录与角色说明明确“跨部门需额外授权” |
| 普通员工 `user` | 本部门 | 本部门；采购申请仍保留提交/修改/删除只能本人操作的限制 | 不再通过“已通过申请”绕过部门范围 |
| 自定义角色 | 默认本部门 | 默认本部门 | 需管理员在角色管理中显式勾选 `data:all-departments` 才能跨部门 |

权限编码 `data:all-departments` 已加入 `PERMISSION_CATALOG`，角色管理页可直接勾选；
审批员默认权限与管理员自动全量权限保持一致。

## 行级规则矩阵

所有列表查询使用 `departmentWhere(user)`，并把部门条件与关键字/状态等 `OR` 条件放入同一个 `AND`
数组，避免搜索条件覆盖隔离条件。所有单条记录在读取或变更前都执行一次归属二次校验，
更新/删除语句同时带上 `department` 条件，降低并发切换归属的风险。

| 业务对象 | 列表/统计 | 单条、写入、审批与联动 |
| --- | --- | --- |
| 供应商 | 本部门供应商列表、经营首页供应商排行 | 详情、修改、删除二次校验；创建归属当前账号或跨部门账号指定部门；报价/订单引用供应商时校验供应商归属 |
| 采购申请 | 工作台、采购协同中心、审批待办、审批历史、申请列表 | 详情、按单号查询、提交、审批、修改、驳回重提、删除、幂等重放均校验归属；审批待办只取本部门（跨部门角色取全公司）；创建继承当前账号部门 |
| 询价单 | 本部门列表与数量统计 | 创建必须关联本部门已通过申请并继承申请部门；详情、修改、删除、发送、关闭二次校验归属 |
| 供应商报价 | 列表、经营趋势与数量统计 | 录入时校验询价与供应商归属并继承询价部门；修改、选中、淘汰、删除二次校验归属 |
| 采购订单 | 订单列表、经营金额/状态/逾期、待入库统计 | 创建/按报价生成/修改/删除/确认/入库均校验归属；直接创建可指定部门仅限跨部门账号；入库流水继承订单部门与操作人 |
| 库存流水与结存 | 流水列表、结存、安全库存、待入库、经营三维库存 | 流水详情变更与删除校验归属；结存、预警和补库建议只汇总本部门流水与待入库订单；新增/修改/删除仍在事务内校验结存不能为负 |
| 采购发票 | 发票列表、经营金额统计 | 开票校验关联订单归属并继承订单部门；修改、删除二次校验，订单状态更新带部门条件 |
| 付款 | 付款列表、经营已付款金额与趋势 | 登记校验发票与订单归属并继承发票部门；修改、删除二次校验付款、发票、订单归属 |
| 审批中心 | 待办、审批记录、经营页审批动态 | 待办按部门过滤；审批动作在事务内重读申请并二次校验归属，仍保留禁止自审、状态机与并发抢占 |
| 经营与工作台 | 申请状态、趋势、订单/付款/发票/库存汇总 | 原生 SQL 按 `o.department`、`s.department`、`p.department` 或关联申请部门过滤；跨部门账号不加条件 |

普通账号跨部门访问单条记录、修改、审批、入库或写入其他部门时，均返回明确的 403 中文错误，
不会被静默改成空列表或伪装成“数据不存在”。AI 工具只通过当前用户 Bearer 调 NestJS 接口，
由业务服务再次执行同样的归属校验，因此跨部门工具调用（包括确认后的写操作）同样会被拒绝。

## 迁移与历史数据回填

迁移文件：`apps/api/prisma/migrations/20261223000000_department_row_scope/migration.sql`。
脚本可重复执行：

1. 规范化 `users.department` 前后空白，空白账号改为 `未分配部门`；设置默认值与非空约束，创建部门索引。
2. 八张核心业务表以 `ADD COLUMN IF NOT EXISTS "department" TEXT` 增量补列。
3. 仅回填空值，已有合法归属不覆盖：
   - `suppliers`：无可追溯创建人，历史数据统一归入 `采购部`。
   - `purchase_requests`：继承申请人 `users.department`，找不到申请人时归入 `未分配部门`。
   - `stock_movements`：继承 `operator_id` 对应用户部门，历史无操作人流水归入 `未分配部门`。
   - `rfqs`：继承关联采购申请部门，孤立数据归入 `未分配部门`。
   - `quotations`：继承询价部门，缺失时回退供应商部门。
   - `purchase_orders`：按采购申请 → 询价 → 供应商优先级继承部门。
   - `purchase_invoices`：继承订单部门。
   - `payments`：继承发票部门。
4. 全部核心表设置 `NOT NULL`，并以 `CREATE INDEX IF NOT EXISTS` 创建部门索引。
5. 为 `approver`、`purchase-approver`、`finance-auditor`、`buyer` 角色写入 `data:all-departments`;
   `department-head` 仅更新说明，不授予跨部门权限。角色不存在时插入 0 行，不报错。

部署顺序应先执行 Prisma 迁移，再发布新 API 与 AI 服务。旧数据回填后，普通账号只能看到本部门或
`未分配部门` 数据，管理员与获得授权的角色可继续看到全量历史数据。

## 全量 AI 工具审计

### 数据表

`python -m app.db.init` 幂等创建 `ai.tool_audit_logs`（不参与 Prisma 迁移，不修改 3A 的 `ai.tool_receipts`）。
每条审计记录独立于确认回执，读工具、写工具草案、确认门禁拒绝与业务写入结果共用同一表。

| 字段 | 说明 |
| --- | --- |
| `id`、`created_at` | 审计 UUID 与写入时间 |
| `user_id`、`user_name`、`role`、`department` | 操作人标识、显示名、操作时角色与部门 |
| `tool_name`、`display` | 工具内部名与中文名 |
| `read_write`、`action` | `read` / `write`；动作如 `tool_call`、`confirm_write`、`cancel_write` |
| `arguments`、`result` | 脱敏并截断后的 JSON 摘要（参数/结果上限约 800 字符，单字符串 300 字符，数组最多 50 项，嵌套最多 6 层） |
| `result_status` | `ok`、`succeeded`、`failed`、`forbidden`、`denied`、`timeout`、`pending_confirmation`、`cancelled`、`expired`、`unknown` 等 |
| `error_message` | 失败时的可读错误信息，最长 1000 字符 |
| `confirmation_required`、`confirmation_status` | 是否需要人工确认与确认状态（`pending`、`confirmed`、`declined`、`cancelled`、`expired`、`not_required` 等） |
| `confirmed_by`、`confirmed_by_name`、`confirmed_role`、`confirmed_department`、`confirmed_at` | 仅在实际通过确认门禁后填写；拒绝、取消、过期仅保留操作账号 |
| `allowed`、`deny_reason` | 是否允许与拒绝原因编码（无权限、工具停用、熔断、未确认、跨账号确认、业务越权等） |
| `run_id`、`trace_id`、`thread_id`、`receipt_id` | 与运行、工具 trace、LangGraph 会话线程和 3A 确认回执关联 |
| `source_scope`、`duration_ms` | 来源接口与执行耗时 |
| `source`、`client` | 调用入口（`chat` / `mcp`）与 MCP 客户端名称/版本；旧记录默认 `chat` |

索引覆盖创建时间倒序、用户+时间、部门+时间、工具+时间、结果/允许+时间与运行关联。

### 覆盖范围与失败隔离

- 所有经过 FastAPI `ToolRuntime` 的工具调用都写审计：未知工具、权限不足、工具停用、熔断、
  参数非法、超时、业务拒绝、读工具成功、写工具草案与确认回执。
- 确认门禁的未确认、跨账号确认、过期、权限不足、取消、业务成功、业务失败、业务未知均单独留痕；
  未确认与取消不会触发业务写入。
- 敏感键（`password`、`secret`、`token`、`authorization`、`cookie`、`api_key`、`credential` 等）
  统一替换为 `[已脱敏]`，不记录原始 Authorization 或密钥。
- 审计写入通过 `safe_record_audit` 捕获异常并只记服务端日志，审计库不可用时不改变工具返回、
  确认结果或业务写入。
- n8n 原生 Webhook 分支中的内部 HTTP 工具由 n8n 直接调用 NestJS，不经过 FastAPI `ToolRuntime`，
  因此不写入 `ai.tool_audit_logs`；该分支仍受 NestJS 业务权限与部门隔离约束。网页助手默认的
  FastAPI Agent 后端覆盖完整工具审计。
- MCP 客户端经 `/api/ai/mcp` 调用的工具同样经过 `ToolRuntime`，审计 `source='mcp'` 并记录
  `client`；确认门禁的 `confirm_write` 也写入同一来源标记。详见 [docs/mcp-server.md](mcp-server.md)。
- A2A 客户端经 `/api/ai/a2a` 委派的任务复用 LangGraph 与 `ToolRuntime`，审计
  `source='a2a'` 并记录客户端名称；任务访问默认按创建者隔离，管理员或
  `data:all-departments` 可跨账号查看。详见 [docs/a2a.md](a2a.md)。

### 保留策略

当前不自动清理审计表，避免误删仍需追溯的越权或未知写操作记录。建议生产环境：

- 在线保留至少 180 天，涉及财务、审批、越权拒绝的记录保留 365 天或按审计合规要求延长；
- 清理前先按部门与时间导出归档，再按 `created_at` 分批删除；
- 禁止直接截断表；如需自动过期，应作为独立运维任务配置并保留删除审计。

## 管理 API

所有审计接口复用 FastAPI `Authorization: Bearer <token>`，通过 NestJS `/api/auth/session` 校验，
仅 `role=admin` 可访问；普通账号与匿名访问返回 403 / 401，不能读取他人审计数据。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/ai/audit-logs/options` | 筛选候选：已出现部门、结果状态、操作人（最多 200 个）与全部已注册工具 |
| `GET /api/ai/audit-logs` | 分页列表，支持 `user_id`、`department`、`tool_name`、`result_status`、`allowed`、`read_write`、`from`、`to`、`page`、`page_size`；默认最近 30 天 |
| `GET /api/ai/audit-logs/{audit_id}` | 单条详情：脱敏参数/结果、错误、确认人、运行与回执关联 |

`allowed` 查询参数支持 `true/false`（也兼容 `allowed/denied`、`1/0`）；`read_write` 只允许 `read` 或 `write`。
`/api/ai/tools` 的工具目录和 `governance` 均返回 `data_scope`（当前为 `department`），供页面展示数据范围。

## 页面入口

- 路由：`/ai/audit`，页面 `apps/web/src/views/tools/ToolAuditView.vue`，路由守卫与菜单均要求管理员。
- 导航：后台“系统管理”分组新增“AI 工具审计”。
- 筛选与列表：日期范围、操作人、部门、工具、结果状态、允许/拒绝、读写类型与分页；列表展示时间、
  操作人/角色、部门、工具/动作、读写、允许/拒绝、结果状态、确认状态与运行 ID。
- 详情抽屉：操作人与确认人字段、允许/拒绝及原因、错误信息、脱敏参数摘要、结果摘要、
  `run_id`/`trace_id`/`thread_id`/`receipt_id` 与来源接口。
- 互跳：审计页顶部可跳转“工具清单”和“运行观测”；`/ai/tools`、`/ai/observability` 顶部均新增
  另外两个页面的跳转按钮，工具目录与详情展示所需权限、治理策略和“数据范围”。

## 局限与未完成

- 行级隔离在应用层完成，未启用 PostgreSQL Row Level Security；直接连业务库的运维账号不受此规则约束。
- 部门为自由文本，没有组织树、部门继承或改名同步；改名后需同步更新用户与业务单据的 `department`。
- 物料主数据保持全局，库存结存按部门流水分别计算；同一物料在不同部门不共享可用库存。
- 历史供应商无创建人字段，统一回填为 `采购部`；历史无操作人库存流水归入 `未分配部门`，需业务方按实际归属复核。
- 旧工具日志仍保留在 `ai.tool_traces`；新审计表只记录升级后的调用，不回溯补齐历史 trace。
- n8n 原生分支不写本审计表，详见上文覆盖范围。
- 审计页只做了类型检查与生产构建，本轮未在真实管理员浏览器会话中逐项点验，也尚未接入 OTel/Langfuse。
