# n8n AI 通用创建流程

当前 Web 助手在 `AI_AGENT_BACKEND=n8n` 时，支持通过自然语言创建供应商、物料和采购单。模型只负责识别意图、提取本轮字段和生成回复；字段校验、缺失追问、确认门禁、权限复检与事务写入均由确定性代码完成。

## 支持的操作

```text
supplier_batch_create
material_batch_create
purchase_order_create
```

对应的业务接口：

```text
POST /api/suppliers/batch
POST /api/materials/batch
POST /api/orders
```

三个业务接口只允许管理员调用。供应商和物料使用 Prisma 事务批量写入；采购单由后端校验供应商、物料、数量和单价后生成单号、金额与明细快照。

## 状态机

```text
用户提出创建请求
  -> save_write_draft 保存稀疏草稿
  -> 服务端按 index 合并本轮字段
  -> 服务端计算缺失字段
  -> Agent 追问或返回固定预览
  -> 用户明确回复“确认创建”
  -> confirm_write_draft 重新校验用户权限
  -> 调用 NestJS 事务接口写入业务表
  -> 返回真实 ID、单号、金额或错误
```

任何未齐全的草稿都不能确认；普通询问、补充字段和否定表达不会触发写库。用户切换创建对象时，旧活动草稿自动取消。

## FastAPI 接口

n8n 调用以下接口时必须同时携带当前用户 `Authorization: Bearer ...` 和 `X-Bridge-Token`：

```text
GET  /api/ai/write-drafts/operations/current-active
POST /api/ai/write-drafts/operations/{operation}/merge
POST /api/ai/write-drafts/operations/active/confirm
POST /api/ai/write-drafts/operations/active/cancel
```

`session_id` 使用 n8n 生成的 `用户ID:安全会话摘要`。确认和取消接口由服务端读取当前活动草稿，不要求模型再次提供 `operation`。

## n8n 工具

`采购 Agent-DS` 连接以下工具：

```text
save_write_draft
confirm_write_draft
cancel_write_draft
list_suppliers
list_materials
get_inventory
get_purchase_request_status
list_pending_approvals
```

三个写工具必须使用 `POST`。`save_write_draft` 的 `items` 由 `$fromAI(..., 'json', [])` 生成后，在 HTTP Request Tool 中显式解析为数组，避免 n8n 将 JSON 数组作为字符串发送给 FastAPI。

明确出现“创建、新增、录入、导入、修改”等写意图时，`识别写操作入口` 直接进入 `采购 Agent-DS`，不再先调用分类模型。已有活动草稿时也直接进入写操作 Agent，保证多轮补充和确认使用同一会话上下文。

## 字段规则

供应商必填：

```text
code、name
```

物料必填：

```text
code、name、unit
```

采购单必填：

```text
supplier_id、lines
lines[].material_id、lines[].quantity、lines[].unit_price
```

批量创建时，首轮必须按用户顺序生成从 `1` 到 `requested_count` 的每个 `index`，不能漏项或把后一项字段合并到前一项。

## 验收

```text
帮我创建2个供应商，编码 SUP-A001 和 SUP-A002，名称 华北机电和滨海轴承
帮我创建2个物料。物料1：编码 MAT-A001，名称 抗磨液压油，单位 桶。物料2：编码 MAT-A002，名称 密封圈，单位 个。
帮我创建1张采购单。供应商ID：...。明细1：物料ID ...，数量2，单价10元。明细2：物料ID ...，数量3，单价20元。
```

每次创建都应分两轮验收：

1. 首轮只出现草稿预览，查询业务表时数量不变。
2. 回复“确认创建”后业务表才出现记录，`ai.write_drafts.status` 变为 `completed`。

采购单还应核对 `total_amount` 等于所有 `quantity × unit_price` 之和，明细 JSON 中的物料编码、名称和单位来自数据库中的真实物料。
