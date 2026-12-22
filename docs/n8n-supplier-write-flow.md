# n8n 多轮供应商创建流程（历史版）

> 当前实现已扩展为供应商、物料和采购单共用的通用写操作状态机，请优先查看 `docs/n8n-ai-write-operations.md`。本文保留供应商单项流程的设计过程。

目标是把“帮我创建 5 个供应商”拆成可验证的多轮状态机：

```text
识别写操作
  -> 创建服务端草稿
  -> 小模型逐轮追问缺失字段
  -> 信息齐全后生成固定预览
  -> 用户明确确认
  -> 后端事务批量写入
  -> 返回真实创建结果
```

模型负责理解用户输入和自然语言回复，缺失字段、确认门禁和最终写库全部由确定性代码完成。

## 后端接口

以下接口只供 n8n 内部调用，必须同时携带：

```text
Authorization: 当前采购系统登录用户的 Bearer Token
X-Bridge-Token: $env.N8N_BRIDGE_SECRET
```

接口清单：

```text
GET  /api/ai/write-drafts/suppliers/current
POST /api/ai/write-drafts/suppliers
POST /api/ai/write-drafts/suppliers/confirm
POST /api/ai/write-drafts/suppliers/cancel
```

保存草稿时只提交本轮新增或修改的字段，服务端按 `index` 合并：

```json
{
  "session_id": "用户ID:线程ID",
  "requested_count": 5,
  "suppliers": [
    {
      "index": 1,
      "code": "SUP-001",
      "name": "华北机电"
    }
  ]
}
```

最终确认由服务端重新校验当前用户角色，并调用 NestJS：

```text
POST /api/suppliers/batch
```

该接口只允许管理员使用，在同一 Prisma 事务内创建全部供应商。任一条失败时整批回滚。

## 推荐画布结构

在现有桥接工作流中增加“分类前快捷判断”，避免已经处于供应商收集中的后续消息再次被慢分类模型拖成超时：

```text
Webhook
  -> 校验桥接请求
  -> 校验登录状态
  -> 读取供应商草稿
  -> 识别写操作入口
  -> If（是否供应商写操作）
       true  -> 组装供应商上下文 -> 采购 Agent-DS
       false -> 判断是不是问的相关内容 -> 原模型分流
```

现有的 `fast` 和 `quality` 分流继续保留。`fast` 分支仍进入 `采购 Agent-DS`；`quality` 分支继续走知识库和 `采购 Agent-GPT`。

## 1. 读取供应商草稿

新增一个 `HTTP Request` 节点，名称设为 `读取供应商草稿`：

```text
Method: GET
URL:
={{ $env.PROCURE_AI_BASE_URL + '/api/ai/write-drafts/suppliers/current?session_id=' + encodeURIComponent($('校验桥接请求').first().json.sessionKey) }}
```

Headers：

```text
Authorization: ={{ $('校验桥接请求').first().json.authorization }}
X-Bridge-Token: ={{ $env.N8N_BRIDGE_SECRET }}
Accept: application/json
```

选项：

```text
Timeout: 8000 ms
On Error: Continue
```

连续追问依赖 `sessionKey`，不要让模型生成或修改该值。

## 2. 识别写操作入口

新增 `Code in JavaScript` 节点，名称设为 `识别写操作入口`：

```javascript
// 活动草稿直接进入写操作链路；新请求只识别明确的创建供应商表达。
const request = $('校验桥接请求').first().json
const draft = $json.data || null
const text = String(request.chatInput || '').replace(/\s+/g, '')
const asksHow = /(怎么|如何|需要什么|需要哪些|流程|规则|能不能)/.test(text)
const createSupplier =
  /(创建|新建|新增|录入).{0,8}(供应商)/.test(text) ||
  /(供应商).{0,8}(创建|新建|新增|录入)/.test(text)

return [{
  json: {
    ...request,
    supplierDraft: draft,
    supplierDraftActive: Boolean(draft),
    supplierWriteShortcut: !asksHow && createSupplier
  }
}]
```

## 3. If（是否供应商写操作）

条件使用 OR：

```text
{{ $json.supplierDraftActive }} is true
OR
{{ $json.supplierWriteShortcut }} is true
```

True 分支连接后续“组装供应商上下文”；False 分支连接现有分类 Agent。

## 4. 组装供应商上下文

新增 JavaScript 节点 `组装供应商上下文`：

```javascript
// 每轮把服务端草稿明确交给 Agent，避免只依赖聊天记忆。
const request = $json
const draftText = request.supplierDraft
  ? `\n\n当前服务端供应商草稿：\n${JSON.stringify(request.supplierDraft)}`
  : ''

return [{
  json: {
    ...request,
    prompt: `${request.chatInput}${draftText}`
  }
}]
```

将该节点连接到 `采购 Agent-DS`。

## 5. 保存供应商草稿工具

在 `采购 Agent-DS` 下新增 `HTTP Request Tool`：

```text
名称：save_supplier_batch_draft
方法：POST
URL：={{ $env.PROCURE_AI_BASE_URL + '/api/ai/write-drafts/suppliers' }}
```

Headers：

```text
Authorization: ={{ $('校验桥接请求').first().json.authorization }}
X-Bridge-Token: ={{ $env.N8N_BRIDGE_SECRET }}
Accept: application/json
Content-Type: application/json
```

JSON Body 建议使用：

```javascript
{{
  {
    session_id: $('校验桥接请求').first().json.sessionKey,
    requested_count: Number($fromAI(
      'requestedCount',
      '用户希望创建的供应商总数，必须是 1 到 20 的整数',
      'number'
    )),
    suppliers: $fromAI(
      'suppliers',
      '本轮新增或修改的供应商字段数组。每项必须带 index，从 1 开始；只传用户本轮提供的 code、name、contact_name、contact_phone、email、address、status，未知字段不要编造。',
      'json',
      []
    )
  }
}}
```

Tool Description：

```text
创建或补全供应商批量创建草稿，不会写业务表。用户提出创建供应商时，首轮即使没有任何字段也要调用，并在 suppliers 中传空数组。后续只提交本轮新增或修改的供应商槽位。服务端返回的 data.question、data.missing_fields 和 data.preview_markdown 是追问与预览的准确依据。
```

## 6. 确认批量创建工具

在同一个 `采购 Agent-DS` 下新增无参数 `HTTP Request Tool`：

```text
名称：confirm_supplier_batch
方法：POST
URL：={{ $env.PROCURE_AI_BASE_URL + '/api/ai/write-drafts/suppliers/confirm' }}
```

Headers 与保存工具相同。

JSON Body：

```javascript
{{
  {
    session_id: $('校验桥接请求').first().json.sessionKey,
    confirmation_text: $('校验桥接请求').first().json.chatInput
  }
}}
```

`confirmation_text` 必须取用户当前轮原始消息，不能让模型生成。即使模型误调用确认工具，后端只要发现“可以怎么创建”“先不创建”等非明确确认表达，也不会写库。

Tool Description：

```text
只有用户当前轮明确回复“确认创建”“可以创建”“执行创建”“同意创建”等肯定指令时才能调用。该工具会真实批量写入供应商，成功后不得再次调用。普通询问、补充字段和否定表达都不得调用。
```

### 6.1 取消供应商草稿工具

用户明确回复“先不创建了”“取消创建”时，调用取消接口结束当前会话草稿：

```text
名称：cancel_supplier_batch
方法：POST
URL：={{ $env.PROCURE_AI_BASE_URL + '/api/ai/write-drafts/suppliers/cancel' }}
```

Headers 与保存工具相同，JSON Body 为：

```javascript
{{
  {
    session_id: $('校验桥接请求').first().json.sessionKey
  }
}}
```

该工具只结束草稿，不会写入供应商。

## 7. 修改采购 Agent 提示词

在 `采购 Agent-DS` 的 System Message 中增加：

```text
# 供应商批量创建
1. 当用户要求创建、新建、新增或录入供应商时，必须先调用 save_supplier_batch_draft，不能直接声称已创建。
2. 首轮只提取用户已经明确说出的字段；没有字段时 suppliers 传空数组。requestedCount 必须是用户明确给出的数量。
3. 每一轮的 data.question 是最权威的追问依据，只询问该问题列出的缺失项，不要重复询问已经完整的供应商。
4. 后续轮次根据“当前服务端供应商草稿”定位用户说的“第一家/第二家”，只提交对应 index 的新增或修改字段。
5. 信息未齐全时不得调用 confirm_supplier_batch，也不得生成虚假预览。
6. 信息齐全时原样展示 data.preview_markdown，并明确提示用户回复“确认创建”后才会写入系统。
7. 只有用户当前轮明确确认创建时，才能调用 confirm_supplier_batch。一次用户确认最多调用一次。
8. 确认工具返回 ok=true 后，再报告真实创建数量、供应商编码和供应商名称；ok=false 时原样说明 error.message。
9. 用户没有说明数量时，先询问要创建几家供应商，不要自行假定为 1 家或 5 家。
10. 创建供应商不需要检索知识库，也不要把缺失字段交给复杂模型自由推理。
11. 用户明确说“先不创建了”或“取消创建”时调用 cancel_supplier_batch，并告知草案已取消。
```

`采购 Agent-DS` 的 User Message 建议设为：

```text
={{ $json.prompt ?? $('校验桥接请求').first().json.chatInput }}
```

分类 Agent 的提示词也补充：

```text
创建、新增、批量录入供应商属于采购业务，isProcurement=true，modelProfile=fast。
```

## 8. 验收顺序

依次测试：

1. `帮我创建5个供应商`
   - 期望调用 `save_supplier_batch_draft`。
   - 聊天回复只追问 5 家的编码和名称。
2. `第一家，编码 SUP-001，名称 华北机电`
   - 期望只更新第 1 家，仍提示第 2 至第 5 家缺字段。
3. 分多轮补齐其余 4 家。
   - 每家至少包含编码和名称；联系人、电话、邮箱、地址可选。
4. 信息齐全后检查：
   - `data.status = pending_confirm`
   - 返回固定 Markdown 预览。
   - 此时数据库 `suppliers` 表仍未新增记录。
5. 输入 `先不创建了`
   - 不得调用确认工具。
6. 输入 `可以创建吧`
   - 调用 `confirm_supplier_batch`。
   - n8n 执行记录应出现 `save_supplier_batch_draft`、`confirm_supplier_batch`。
   - `suppliers` 表实际新增 5 条。
7. 再输入一次 `确认创建`
   - 不得再次创建，返回“当前没有可确认的供应商草案”。

查库验证：

```sql
SELECT id, session_id, status, payload, missing_fields, result, error
FROM ai.write_drafts
ORDER BY created_at DESC
LIMIT 10;
```

只有 `status='completed'` 且 `result` 有真实供应商 ID 时，才说明写入完成。

## 9. 发布前检查

- `save_supplier_batch_draft` 和 `confirm_supplier_batch` 都必须连接 `采购 Agent-DS` 的 `ai_tool` 端口。
- 两个工具都透传当前用户 Authorization，不能使用管理员固定 Token。
- 当前用户必须是管理员，否则后端返回 `forbidden_tool`。
- `X-Bridge-Token` 必须与 FastAPI 的 `AI_N8N_BRIDGE_TOKEN` 一致。
- 修改工作流后先手动执行三条分支，再发布。
- 公网演示结束后，将 `5678` 安全组来源收紧到自己的公网 IP。
