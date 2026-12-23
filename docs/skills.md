# Skill 模板体系

本文记录升级计划第 4 阶段 D 的交付：用仓库版本化的 YAML Skill 模板约束单轮聊天的提示词、工具白名单与知识范围。实现复用现有 `ToolRuntime`、权限矩阵、审计、写操作确认、RAG 检索链路、LangGraph 与 Vue 助手浮层，没有重写 Agent，也没有新增数据库表或 OpenTelemetry / Langfuse 依赖。

## 定位与边界

Skill 是“按场景选择的一套聊天配置”，不是新的 Agent、不是独立权限系统，也不替代业务服务鉴权：

- 不传 `skill_id` 时保持原行为：原系统提示词、全部可用工具、原检索范围与 SSE 结构都不变。
- 选择 Skill 后，只在该轮聊天叠加技能提示词、工具白名单与知识范围；用户权限、部门隔离、写操作确认与审计继续走既有链路。
- Skill 的知识范围只能收窄可见文档，不能授予文档权限；与 3B 文档发布状态、时间窗、角色和部门鉴权为 AND 关系。
- 当前 Skill 只作用于 Python Agent 的 `/api/ai/chat`；MCP、A2A 与 n8n 分支不接收 `skill_id`，继续使用各自原有工具与权限行为。

## 模板字段规范

模板放在 `apps/ai/app/skills/*.yaml` 或 `*.yml`，每个文件定义一个 Skill。加载时使用 Pydantic 严格校验，出现未知字段、空提示词、未知工具或重复 `id` 都会报错并阻止服务带病启动。

| 字段 | 类型 | 必填 | 规则与用途 |
| --- | --- | --- | --- |
| `id` | 字符串 | 是 | 稳定唯一标识，匹配 `^[a-z][a-z0-9_-]{1,63}$`；聊天请求通过它选择 Skill |
| `name` | 字符串 | 是 | 展示名称，1–80 字符；用于页面、SSE 与提示词标识 |
| `description` | 字符串 | 是 | 一句话简介，1–300 字符；用于技能列表与选择入口 |
| `version` | 字符串 | 是 | 版本号，匹配 `^\d+\.\d+(\.\d+)?$`；YAML 中必须加引号，避免被解析为浮点数 |
| `system_prompt` | 字符串 | 是 | 技能提示词，非空且不超过 6000 字符；运行时追加到基础系统提示词之后 |
| `allowed_tools` | 字符串数组 | 否 | 工具名白名单，默认 `[]`，最多 30 项且自动去重；未知工具名在加载阶段报错 |
| `knowledge_scope` | 对象 | 否 | 知识范围，默认空对象；字段仅允许 `categories`、`tags`、`departments`、`document_ids` |
| `triggers` | 字符串数组 | 否 | 触发词提示，最多 20 项；当前只用于说明和后续扩展，不做自动路由 |
| `examples` | 字符串数组 | 否 | 示例问题，最多 20 项；用于文档和场景说明 |
| `enabled` | 布尔 | 否 | 是否启用，默认 `true`；停用后不出现在列表，聊天选择返回 403 |

`knowledge_scope` 四个维度均为最多 50 项、单项不超过 128 字符的字符串数组：

| 维度 | 对应现有文档字段 | 语义 |
| --- | --- | --- |
| `categories` | `ai.documents.meta->>'category'` | 文档类别精确匹配，例如“采购流程” |
| `tags` | `meta.tags`（数组；兼容旧字符串标签） | 标签有交集即命中 |
| `departments` | 优先 `ai.documents.department`，空值回退 `meta->>'department'` | 文档归属部门精确匹配 |
| `document_ids` | `ai.documents.id` | 每项必须是 UUID，用于把技能限定到指定文档 |

同一维度内的多个值是 OR，不同维度之间是 AND；例如同时配置 `categories: [供应商管理]` 与 `departments: [采购部, 财务部]`，文档必须属于“供应商管理”，且部门为采购部或财务部。未配置 `knowledge_scope` 时保留当前账号原本的检索可见范围，不额外裁剪。

### 完整示例

```yaml
# 采购申请助手：库存缺口与供应商查询，写入仍走确认卡片。
id: purchase-request-assistant
name: 采购申请助手
description: 围绕物料库存缺口、供应商选择与采购申请创建提供操作协助，写操作仍需用户确认。
version: "1.0.0"
enabled: true
allowed_tools:
  - get_inventory
  - list_suppliers
  - create_purchase_request_draft
knowledge_scope:
  categories:
    - 采购流程
    - 计划与授权
    - 验收与入库
triggers:
  - 申请
  - 补货
  - 建单
examples:
  - 抗磨液压油库存不够，帮我按缺口生成采购申请
system_prompt: |
  你是采购申请助手。回答前先查询实时库存与供应商档案，按 [D编号] 标注数据回执；
  需要建单时只生成待确认草案，并提醒用户核对物料、数量与供应商后点击确认，确认前不会落库。
```

## 仓库内置示例 Skill

当前内置 3 个模板，分别覆盖制度问答、申请操作和风险分析；工具白名单与知识范围各不相同：

| 文件 | `id` | 名称 | `allowed_tools` | `knowledge_scope` |
| --- | --- | --- | --- | --- |
| `apps/ai/app/skills/procurement-policy.yaml` | `procurement-policy` | 采购制度问答 | 无业务工具 | 类别：采购流程、采购方式、计划与授权、合规与档案 |
| `apps/ai/app/skills/purchase-request-assistant.yaml` | `purchase-request-assistant` | 采购申请助手 | `get_inventory`、`list_suppliers`、`create_purchase_request_draft` | 类别：采购流程、计划与授权、验收与入库 |
| `apps/ai/app/skills/supplier-risk-analysis.yaml` | `supplier-risk-analysis` | 供应商风险分析 | `list_suppliers`、`get_purchase_order_status`、`get_quotation_comparison`、`get_invoice_status`、`get_payment_status` | 类别：供应商管理、合同管理、付款与结算；部门：采购部、财务部、质检部 |

选择“采购制度问答”时不会向模型暴露任何业务工具；选择“采购申请助手”时不会出现审批或风险分析工具；选择“供应商风险分析”时不会出现建单或审批写工具。

## 版本化、加载与校验

- 默认目录是 `apps/ai/app/skills`，已通过 `pyproject.toml` 的 package-data 随 Python 包安装。需要外部模板目录时设置 `AI_SKILLS_DIR`（为空或不设置时使用内置目录）。
- 目录按文件名排序加载全部 `.yaml` / `.yml` 文件；注册表按 `id` 唯一索引。同一 `id` 出现两个文件会在启动时报错，因此一个 Skill 当前只激活一个版本，不能同时加载两个版本。
- 非法模板会抛出带文件名和字段路径的 `SkillValidationError`，`apps/ai/app/main.py` 在启动 lifespan 中调用注册表，直接阻止服务启动；不会静默跳过有问题的模板。
- 以下情况均视为校验失败：目录不存在、YAML 解析失败、顶层不是对象、未知字段、未知工具名、重复 `id`、空提示词或空名称、版本格式错误、`document_ids` 非 UUID、列表超长或包含空白项。
- 模板加载结果按目录缓存在进程内；修改 YAML、启停 Skill 或修改 `AI_SKILLS_DIR` 后需要重启 AI 服务才会生效，本阶段不提供热加载。
- 版本可追溯方式：模板文件由 Git 管理；修改提示词、工具或知识范围时同步提升 `version`。运行时把 `skill.<id>@<version>` 追加到 `prompt_version`，并写入运行元数据、模型 span、检索 span 与工具审计，便于回放和排查。

## 运行时选择与约束

### 1. 技能列表与可用范围

`GET /api/ai/skills` 返回当前账号可用技能，字段包含 `id`、`name`、`description`、`version`、`allowed_tools`、`knowledge_scope`、`knowledge_scope_summary` 与 `enabled`，不返回提示词全文。

- 匿名请求只返回不需要业务工具权限的启用 Skill（例如采购制度问答）。
- 登录请求复用 NestJS 会话解析与 `app/tools/permissions.py` 权限矩阵；Skill 的每个 `allowed_tools` 业务工具都必须对当前账号可用，才会出现在列表。例如普通申请人看不到需要审批权限的 Skill。
- 列表只做模板权限过滤；跨部门行级数据范围仍在真正调用工具时由 NestJS 按当前用户 Bearer 校验，Skill 不会扩大数据范围。

### 2. 聊天请求与错误

`POST /api/ai/chat` 新增可选字段 `skill_id`：

- 未传或传空字符串：完全保持原行为，不追加技能提示词、不加 `skill` 事件、不加技能范围 SQL。
- 未知 `skill_id`：开始 SSE 前返回 404，正文明确说明“技能不存在”。
- 模板 `enabled: false`：返回 403 并说明“已停用”。
- 当前账号无权使用其工具：返回 403 并说明“无权使用”，不开始 SSE。
- `AI_AGENT_BACKEND` 不是 `python`（例如 n8n）：返回 422，因为 n8n 分支会绕过本服务的提示词、工具白名单与知识范围约束，不能假装已生效。
- 登录校验失败或业务服务不可用时，沿用现有降级告警，不开放业务工具；若该 Skill 依赖这些工具，会按无权限拒绝。

### 3. 提示词与观测

选中 Skill 后：

1. `build_messages()` 在基础 `SYSTEM_PROMPT` 与工具提示词之后追加“当前技能：名称（id@version）”，并明确技能指令不能覆盖系统安全边界、权限与工具确认规则。
2. `prompt_version_for(skill)` 在基础提示词版本后追加 `skill.<id>@<version>`；该值写入任务记录、运行观测和模型 span。
3. 运行元数据增加 `skill_id`、`skill_version`、`skill_name`；模型 span 与检索总 span 增加 `skill_id`、`skill_version`。
4. SSE 在 `thread` / `run` 之后发送兼容的 `skill` 事件：`{"id": "...", "name": "...", "version": "..."}`。
5. 未选 Skill 时不添加上述字段或事件，旧运行与回放数据保持兼容。

### 4. 工具白名单与执行层二次校验

- 模型决策前，工具 schema 先按当前账号权限过滤，再按 Skill 的 `allowed_tools` 过滤；白名单外工具不会出现在模型上下文中。
- `ToolRuntime.execute()` 在执行层再做一次白名单校验：即使模型虚构工具名或上下文被构造，白名单外工具也返回 `ok=false`、错误码 `skill_tool_not_allowed`、状态 `forbidden`。
- 拒绝会写入 `ai.tool_audit_logs`：`allowed=false`、`deny_reason=skill_tool_not_allowed`，并在审计 `result.skill` 中记录 `{id, version, name}`。
- 记忆与转人工是会话基础链路：`remember_user_memory` 和 `request_human_handoff` 始终放行，不受 Skill 白名单拦截。它们不参与 Skill 列表可用性门槛，也未配置在模板的 `allowed_tools` 中时仍可被模型看到和调用。
- 原有用户权限校验、工具停用、熔断、参数校验、写操作确认 token、幂等键与回执流程均不变；确认后的写入仍由 `apply_confirmation` 调用 NestJS，不会因 Skill 绕过确认。

### 5. 知识范围过滤

- `knowledge_scope_sql()` 生成类别、标签、部门与文档 ID 条件，在数据库召回阶段同时下推到向量检索和 pg_trgm 词法检索。
- 查询改写产生的多个检索式共用同一范围；精排只对已召回候选排序，不会把范围外片段带回。
- 技能范围 SQL 与 3B 的 `published_document_sql()`、时间窗和 `visibility_sql()` 通过 `AND` 连接：文档既要在 Skill 范围内，也要对当前用户可见且已发布，无权限文档即使落在范围内也不召回。
- 未配置范围时不拼接额外 SQL，保证不选 Skill 的检索语句与旧行为一致。

### 6. 与记忆、转人工、MCP/A2A 的关系

- **长期记忆**：记忆检索、注入、用户隔离与开关逻辑不变；技能提示词只约束回答范围，记忆仍只作背景参考，冲突时以实时工具与知识片段为准。
- **转人工**：显式转人工触发词与 `request_human_handoff` 工具仍可用；技能提示词要求模型不假装人工已回复，转人工后的 `interrupt/resume` 与人工回复队列不变。
- **MCP / A2A**：MCP Server 与 A2A 不接收 `skill_id`，继续暴露/执行原工具注册表，用户权限、确认与审计规则不变；因此 Skill 不是 MCP/A2A 的租户级策略。
- **n8n**：聊天入口固定为 Python；若临时切到 n8n，选 Skill 会得到 422 明确拒绝，避免出现“界面选了但约束没生效”的假象。

## API 与页面入口

### 列表接口

```http
GET /api/ai/skills
Authorization: Bearer <可选，登录后按权限过滤>
```

```json
{
  "items": [
    {
      "id": "purchase-request-assistant",
      "name": "采购申请助手",
      "description": "围绕物料库存缺口、供应商选择与采购申请创建提供操作协助，写操作仍需用户确认。",
      "version": "1.0.0",
      "allowed_tools": ["get_inventory", "list_suppliers", "create_purchase_request_draft"],
      "knowledge_scope": {"categories": ["采购流程", "计划与授权", "验收与入库"]},
      "knowledge_scope_summary": "类别：采购流程、计划与授权、验收与入库",
      "enabled": true
    }
  ]
}
```

### 聊天请求

```http
POST /api/ai/chat
Content-Type: application/json
Authorization: Bearer <登录令牌>

{
  "messages": [{"role": "user", "content": "抗磨液压油库存不够，帮我生成申请"}],
  "use_knowledge_base": true,
  "skill_id": "purchase-request-assistant"
}
```

SSE 事件中的技能回显：

```text
event: skill
data: {"id":"purchase-request-assistant","name":"采购申请助手","version":"1.0.0"}
```

### 页面入口

`apps/web/src/components/ai-assistant.vue` 同时服务首页/后台 AI 浮层与独立 `/ai` 页面（`AiChatView.vue` 只挂载该组件）：

- 输入框上方新增“技能”下拉，默认“通用（不选技能）”，选项显示“名称 · v版本”，旁边显示当前简介；打开浮层或独立页时按当前登录令牌拉取 `/api/ai/skills`。
- 页头显示“名称 · v版本”标签，未选择时显示“通用”；助手消息头记录本轮使用的 Skill 名称与版本。悬停标签可查看知识范围摘要。
- 新建会话重置为通用；发送时固定本轮 `skill_id`，避免请求进行中切换选择造成回显不一致；点击“停止”或权限刷新后不可用的已选 Skill 会回退通用。
- 本阶段没有新增 Skill 管理页面或启停接口；启停与版本变更通过仓库 YAML 和发布流程完成。

## 如何新增 Skill

1. 在 `apps/ai/app/skills/` 新建小写文件名的 `.yaml`，填写唯一 `id`、名称、简介、带引号的版本号与中文提示词。
2. 只为场景必需的业务工具填写 `allowed_tools`；写工具仍必须走确认卡片，不要为了“方便”加入审批或建单工具。
3. 用现有文档元数据设计 `knowledge_scope`，遵循“维度内 OR、维度间 AND”；只想收窄到指定制度时优先用 `categories` / `tags` / `document_ids`。
4. 提升 `version`（例如 `1.0.0` → `1.1.0`），在 `apps/ai/tests/test_skills.py` 或独立测试中覆盖加载、权限过滤、工具拦截与范围检索。
5. 运行 `pytest`、`ruff check .`、mock 评估、前端类型检查/构建和 Compose 配置校验；确认无误后随版本提交，再重启 AI 服务使模板生效。
6. 若需要临时停用，不删除历史文件或权限，先将 `enabled` 设为 `false` 并提交；已选中的客户端会收到 403 并提示改选。

## 复现与验证

```powershell
cd apps/ai
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m pytest tests/test_skills.py -q
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts/run_eval.py --no-write
.venv\Scripts\python.exe scripts/rag_eval.py --embedding hash --modes baseline,rewrite,rerank,full --no-write
```

`tests/test_skills.py` 使用 mock 与临时模板目录覆盖：模板字段/重复 ID/未知工具/坏 YAML 等加载校验、3 个内置 Skill、列表接口按权限过滤、不选 Skill 行为不变、提示词组合与 `prompt_version`/运行元数据/SSE/span 记录、模型工具过滤、执行层越权拦截与审计、知识范围 SQL 与部门文档鉴权 AND、跨部门文档仍被拒绝、未知/停用/无权 Skill 报错，以及检索范围参数透传。

## 局限与未完成项

- 管理面仍是仓库模板：没有 Skill 管理后台、在线编辑、启停接口或按租户覆盖；变更需要提交、发布和重启。
- 不提供多版本并行、灰度或 A/B 发布；版本只作为当前模板的追踪标识，旧版本通过 Git 历史保留。
- `triggers` 尚未实现自动推荐或自动路由，用户需显式选择；界面不展示 `examples` 列表。
- `knowledge_scope` 使用元数据精确匹配，不做部门树继承、模糊标签或文档内容关键词过滤，也不会授予文档权限。
- `remember_user_memory` 与 `request_human_handoff` 作为会话基础工具隐式放行；如果业务要求某个 Skill 连记忆写入或转人工都禁止，需要再增加独立开关，本阶段未做。
- MCP、A2A 与 n8n 分支不应用 Skill；其中 n8n 聊天入口选择 Skill 会直接 422 拒绝。
- 现有 20 条 Agent 评估与 80 条检索评估未按 Skill 单独建立基准；本阶段只验证模板机制与原回归不退化。
- 真实模型、浏览器人工验收与线上 n8n 长期运行不在本阶段自动化范围内，需部署后按场景回归。
