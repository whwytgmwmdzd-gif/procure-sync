# AI 服务

Python 3.11+ / FastAPI / Pydantic v2，提供通用对话、采购知识库检索增强问答、文档治理和 Agent 工具调用。聊天会按问题类型选择 RAG 或工具：制度类问题注入知识库片段，库存、供应商、申请状态、审批待办和建单走工具。业务数据只能通过 `services/business_api.py` 调用 NestJS HTTP 接口；本服务仅读写 PostgreSQL 的 `ai` schema，不直连采购业务表。

## Agent 架构

```text
浏览器 AI 浮层
   │  POST /api/ai/chat（SSE，转发 Authorization）
   ▼
FastAPI 路由 ──► RAG 检索（pgvector，ai schema）
   │
   ▼
LangGraph StateGraph（最多 5 次工具调用 / 每次图调用 30 秒）
   │  prepare → decide → tools → 条件跳转
   │  写入草案 → interrupt → /confirm 或 /cancel 恢复
   ▼
LLM（OpenAI 兼容 function calling）
   │  tool_call / tool_result
   ▼
Tool Runtime（参数校验、8 秒超时、错误转换、确认 token、trace）
   │  GET /inventory/summary、GET /inventory/movements、GET /suppliers
   │  GET /purchase-requests/by-no/:no、GET /orders、GET /quotations
   │  GET /invoices、GET /payments、GET /approvals/pending
   │  POST /purchase-requests（仅确认后）
   ▼
NestJS API（登录会话、角色权限、业务规则）
   │
   ▼
PostgreSQL（public 业务表 + ai.tool_traces + ai.confirmations
            + ai.checkpoints / checkpoint_blobs / checkpoint_writes）
```

图、状态字段、检查点表和中断恢复流程见 [docs/langgraph-agent.md](../../docs/langgraph-agent.md)。没有配置 `AI_LLM_API_KEY` 时自动切换到确定性 mock 决策节点：按关键词匹配固定工具序列，仍会真实调用 NestJS 接口并生成待确认草案，保证无 Key 也能演示和测试。

每轮对话的运行 ID、LangGraph 节点 span、模型 span（TTFT/token）、检索耗时、工具 trace、用户反馈与 Bad Case 候选统一沉淀在 `ai` schema，管理端入口为 `/ai/observability`。采集点、指标口径、迁移步骤与回流水线见 [docs/observability.md](../../docs/observability.md)。

## 工具清单

所有参数使用 Pydantic 模型生成 JSON Schema，返回值统一为 `{"ok": true/false, "data": ..., "error": {"code","message"}}`；错误信息为模型可读中文，例如「物料『钢材』不存在，可选：抗磨液压油、深沟球轴承」。

| 工具 | 类型 | 所需权限 | 参数 | 说明 |
| --- | --- | --- | --- | --- |
| `get_inventory` | 只读，直接执行 | `inventory:read` | `material_name?` | 查物料结存、安全库存、是否低于阈值和缺口 |
| `list_suppliers` | 只读，直接执行 | `supplier:read` | `keyword?` | 列供应商及启用/停用状态 |
| `get_purchase_request_status` | 只读，直接执行 | `purchase_request:read` | `request_no` | 查申请单阶段、明细与审批记录 |
| `get_purchase_order_status` | 只读，直接执行 | `order:read` | `keyword?`、`status?`、`limit?` | 查订单进度、供应商、金额与预计到货日期 |
| `get_quotation_comparison` | 只读，直接执行 | `quotation:read` | `keyword?`、`status?`、`limit?` | 比较供应商报价并返回当前最低有效价 |
| `get_invoice_status` | 只读，直接执行 | `invoice:read` | `keyword?`、`status?`、`limit?` | 查发票金额、税额、状态与未付余额 |
| `get_payment_status` | 只读，直接执行 | `payment:read` | `keyword?`、`method?`、`limit?` | 查付款金额、方式、时间与对应发票/订单 |
| `get_inventory_movements` | 只读，直接执行 | `inventory:read` | `material_name?`、`type?`、`limit?` | 查最近库存流水与关联单号 |
| `list_pending_approvals` | 只读，直接执行 | `approval:read` | `limit?` | 查当前审批人的待办队列，仅管理员/审批员可用 |
| `create_purchase_request_draft` | 写入，必须确认 | `purchase_request:create` | `items[]`、`supplier_id?`、`remark?` | 校验物料/供应商并生成待确认草案，不落库 |
| `decide_purchase_request` | 写入，必须确认 | `approval:read` + `approval:approve`/`approval:reject` | `request_no`、`action`、`comment?` | 校验申请状态与审批权限并生成通过/驳回草案，确认后审批 |

权限矩阵位于 `app/tools/permissions.py`：`/api/ai/chat` 先用当前 `Authorization` 调 NestJS `/auth/session` 解析角色，优先把会话返回的 `permissions` 映射为 AI 工具权限，只把当前账号可用的工具声明发给模型；执行层再校验一次，模型虚构工具名也无法绕过。匿名访客仍可做知识库问答，但不会获得任何业务工具；登录校验失败时发送 `warning` 事件并按匿名处理。

工具的数据范围由 `ToolSpec.data_scope` 声明（当前均为 `department`），随 `/api/ai/tools` 目录返回并在工具清单页展示。列表、详情、写入与审批的真实行级隔离由 NestJS 按当前用户 Bearer 与 `users.department` 执行，AI 服务不直连业务表；跨部门角色需 `data:all-departments`。全量工具调用审计写入 `ai.tool_audit_logs`，管理员可在 `/ai/audit` 查询，字段与保留策略见 [docs/access-control.md](../../docs/access-control.md)。

采购申请模型没有供应商外键，`supplier_id` 只写入申请事由备忘，避免伪造不存在的关联。写入工具第一次执行只返回 `pending_confirmation` 和一次性 token；图在 `await_confirmation` 节点 `interrupt`，`POST /api/ai/confirm` 校验 token、账号归属与当前角色后恢复图，由 `apply_confirmation` 节点调用 NestJS 创建申请。`POST /api/ai/cancel` 消费 token 并以 `cancelled` 恢复图，不写业务表。

审批写工具 `decide_purchase_request` 复用同一条确认链路：聊天阶段只生成通过/驳回草案，确认后由 `apply_confirmation` 调用 `/purchase-requests/{id}/approve|reject`。创建和审批确认都会写 `ai.tool_receipts`，记录确认人、角色、时间、参数摘要、三态结果与 `run_id`/`thread_id`；超时、5xx 或连接中断保持 `unknown`，管理员可在 `/ai/tools` 的确认回执页人工核对并留痕。读工具可配置一次超时重试与短时熔断，写工具不自动重试。n8n 时代的多轮写草稿接口默认下线（`AI_LEGACY_WRITE_DRAFTS_ENABLED=false`，返回 410），代码与 `ai.write_drafts` 仅保留兼容，不再作为网页写路径。完整治理策略、页面入口和局限见 [docs/tool-platform.md](../../docs/tool-platform.md)。

转人工不再只看金额：金额达到阈值、明细缺少预计单价、存在重复物料、明细超过 5 条或单条数量超过 1000，都会在确认卡片返回 `handoff_required=true` 与 `handoff_reasons`，由前端提示采购员复核。金额阈值由 `AI_HANDOFF_AMOUNT_THRESHOLD` 控制，置 0 只关闭金额条件。

## Skill 模板体系

`apps/ai/app/skills/` 通过仓库版本化的 YAML 模板定义场景级 Skill，内置“采购制度问答”“采购申请助手”“供应商风险分析”三个示例。模板字段包括 `id`、`name`、`description`、`version`、`system_prompt`、`allowed_tools`、`knowledge_scope`、可选 `triggers` / `examples` 与 `enabled`；服务启动时严格校验重复 `id`、未知字段、未知工具和空提示词，非法模板会阻止启动或明确报错，不会静默带病运行。目录可通过 `AI_SKILLS_DIR` 覆盖，默认使用内置目录且按进程缓存。

`GET /api/ai/skills` 返回当前账号可用的启用模板（匿名只返回无需业务工具权限的 Skill，登录后按现有权限矩阵过滤），不返回提示词全文。`POST /api/ai/chat` 可传可选 `skill_id`；不传或为空时保持原提示词、工具列表、检索范围和 SSE 事件完全不变。选择后：

- 基础系统提示词与技能提示词组合，技能指令不得覆盖安全、权限与写操作确认规则；`prompt_version`、运行元数据、模型/检索 span 记录 `skill.<id>@<version>` 与 `skill_id` / `skill_version`，SSE 增加 `skill` 事件。
- 模型工具列表按 `allowed_tools` 过滤，`ToolRuntime` 执行层二次校验并拦截白名单外工具，返回 `skill_tool_not_allowed` 并写入 `allowed=false` 的审计；`remember_user_memory` 与 `request_human_handoff` 作为会话基础工具始终放行，避免破坏记忆与转人工链路。
- 知识检索在向量与词法两路召回中叠加 `knowledge_scope`（类别、标签、部门、文档 ID；维度内 OR、维度间 AND），并与 3B 文档发布状态、时间窗及角色/部门鉴权继续按 AND 叠加；技能范围不能授予无权限文档。
- 未知、停用或当前账号无权的 Skill 在开始 SSE 前分别返回 404 / 403；`AI_AGENT_BACKEND` 非 `python`（如 n8n）时选择 Skill 返回 422，避免绕过约束。MCP 与 A2A 不接收 `skill_id`，继续走原工具与权限链路。

前端 `ai-assistant.vue`（首页/后台浮层与 `/ai` 独立页共用）增加技能下拉、简介、页头“名称 · v版本”标签与消息技能回显，默认“通用（不选技能）”，新建会话重置为通用。本阶段没有 Skill 管理页面或热加载，启停和版本变更通过 YAML 与发布流程完成。字段规范、示例、API、页面入口与局限见 [docs/skills.md](../../docs/skills.md)。

## 显式偏好

`GET /api/ai/preferences` 与 `PUT /api/ai/preferences` 只保存白名单中的 `response_style`（`concise` / `detailed`）和 `use_markdown`，用于调整回答风格，不推断、不保存供应商、价格、审批结论等业务事实。偏好按登录用户隔离；读取失败时对话继续，不把偏好当作权限或业务依据。

## 知识库治理与检索鉴权

知识库文档现在有完整生命周期：`draft`（草稿）→ `pending_review`（待审）→ `published`（已发布），
支持驳回回草稿、`expires_at` 推导 `expired` 和归档 `archived`。发布记录审核人、审核时间、发布人和发布时间；
编辑已发布文档会生成新的草稿版本，历史版本不删除；回滚生成带审计的新发布版本；重建索引按内容、
切块参数与向量空间指纹幂等执行。详细状态机、权限矩阵、迁移/回滚步骤和 API 清单见
[docs/kb-governance.md](../../docs/kb-governance.md)。

检索权限在数据库召回阶段生效：只命中已发布且处于有效时间窗内的文档，并按 `all`、`roles`、`departments`
过滤当前用户的可见范围；草稿、待审、过期、归档文档不参与检索。`sources`、提示词引用与工具结果不返回无权文档。
管理接口使用 `/api/ai/knowledge/*`，需要登录会话及 `knowledge:view` / `knowledge:manage` 权限；
NestJS 迁移内置 `knowledge-admin` 角色，并在用户会话中返回 `department`。旧 `/api/ai/documents` 上传入口保留，
但改为要求 `knowledge:manage`，上传成功后仍直接发布以兼容既有调用。

## 本地启动

在根目录复制 `.env.example` 为 `.env`，数据库需为 PostgreSQL 16 且安装 pgvector。无任何模型 Key 时也可启动、上传和搜索；聊天会返回明确的 SSE 配置错误。

```powershell
cd apps/ai
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m app.db.init
.venv\Scripts\python -m app
```

Linux/macOS 使用 `.venv/bin/python`。也可使用 `uv venv --python 3.11`、`uv pip install -e ".[dev]"`、`uv run python -m app.db.init` 与 `uv run python -m app`。本地入口监听 127.0.0.1:8000，并在 Windows 上为 psycopg 配置 Selector 事件循环；Linux 可直接执行 `uvicorn app.main:app --host 0.0.0.0 --port 8000`。配置读取顺序为根目录 `.env`、工作目录 `.env`、进程环境变量；后者优先。初始化必须单独执行，普通启动不自动建业务表；服务启动时会在 `ai` schema 幂等创建或升级 LangGraph 检查点表。

## 配置

| 变量 | 默认值 / 用途 |
| --- | --- |
| `AI_LLM_BASE_URL` | `https://api.openai.com/v1`，需包含协议根路径 `/v1` |
| `AI_LLM_API_KEY` | 空；填写后启用真实流式对话 |
| `AI_LLM_MODEL` | `gpt-4o-mini` |
| `AI_LLM_PROVIDER` | `openai_compat`，模型适配器端口；业务层不直接依赖供应商 SDK |
| `AI_EMBEDDING_BASE_URL` / `AI_EMBEDDING_API_KEY` / `AI_EMBEDDING_MODEL` | 三项均空使用 `hash-v1`；真实 OpenAI 兼容 embeddings 服务须全部配置 |
| `AI_EMBEDDING_DIM` | `1024`，范围 1–2000，与 `vector(N)`、HNSW 索引一致 |
| `AI_KB_TOP_K` | `3`，单轮最多注入的知识库片段数 |
| `AI_KB_MIN_SIMILARITY` | `0.45`，低于该余弦相似度的片段不进入提示词 |
| `AI_QUERY_REWRITE_ENABLED` | `false`；开启后复用 `AI_LLM_*` 做指代消解与 2~3 条检索式扩展 |
| `AI_QUERY_REWRITE_TIMEOUT_SECONDS` | `12`；超时、失败或输出非法 JSON 时静默回退原问题 |
| `AI_QUERY_REWRITE_MAX_QUERIES` | `3`；单轮最多使用的检索式数量 |
| `AI_QUERY_REWRITE_HISTORY_MESSAGES` | `4`；送入改写模型的最近历史消息条数 |
| `AI_RERANK_ENABLED` | `false`；开启后对混合召回前 `AI_RERANK_CANDIDATES` 条精排 |
| `AI_RERANK_PROVIDER` | `none`；可选 `http`（TEI / SiliconFlow）或 `local`（ONNX CrossEncoder） |
| `AI_RERANK_CANDIDATES` | `20`；粗排送入精排的候选数 |
| `AI_RERANK_TIMEOUT_SECONDS` | `15`；超时或失败时回退 RRF 顺序并记录日志 |
| `AI_RERANK_BASE_URL` / `AI_RERANK_API_KEY` / `AI_RERANK_MODEL` | HTTP 精排地址、密钥与模型名 |
| `AI_RERANK_MODEL_PATH` | 本地 ONNX 模型目录，需安装 `pip install -e ".[rerank]"` |
| `AI_RERANK_BATCH_SIZE` / `AI_RERANK_MAX_LENGTH` | 本地精排批大小与最大输入长度，默认 `8` / `512` |
| `AI_DATABASE_URL` | 优先使用此连接串，否则复用 `DATABASE_URL`，自动去掉 Prisma 的 `schema` 参数 |
| `AI_CHUNK_SIZE` / `AI_CHUNK_OVERLAP` | `800` / `120`，单位是字符，重叠必须小于块大小 |
| `AI_MAX_UPLOAD_BYTES` | `10485760`，默认最大 10 MiB，最多 2000 个片段 |
| `AI_CORS_ORIGINS` | localhost / 127.0.0.1 的 5173、8080 端口，多个来源用逗号分隔 |
| `AI_API_BASE_URL` | `http://localhost:3000/api`，Agent 工具固定访问的业务服务 |
| `AI_AGENT_MAX_TOOL_CALLS` | `5`，单轮最多工具调用次数，超限返回“请补充信息” |
| `AI_AGENT_MAX_MODEL_CALLS` | `8`，单轮最多模型调用次数，防止反复重试同一问题 |
| `AI_AGENT_MAX_STEPS` | `12`，单轮最多图节点步数，兜住模型与工具来回空转 |
| `AI_CHAT_MAX_MESSAGES` | `16`，每轮最多送入模型的历史消息条数，超出部分压缩成摘要 |
| `AI_CHAT_MAX_CHARS` | `12000`，历史消息正文字符预算，与条数上限同时生效 |
| `AI_CHAT_SUMMARY_MAX_CHARS` | `600`，较早轮次摘要的最大长度 |
| `AI_CHAT_SUMMARY_TIMEOUT_SECONDS` | `6`，摘要模型调用超时；失败时退回确定性摘要且不阻塞问答 |
| `AI_AGENT_TIMEOUT_SECONDS` | `30`，整轮对话墙钟上限，包含模型与工具耗时 |
| `AI_TOOL_TIMEOUT_SECONDS` | `8`，单个工具默认超时 |
| `AI_CONFIRM_TTL_SECONDS` | `300`，写入类工具确认 token 有效期 |
| `AI_MCP_ENABLED` | `false`；MCP Streamable HTTP 端点总开关，开启后 `/api/ai/mcp` 可用 |
| `AI_MCP_SESSION_TTL_SECONDS` | `1800`；MCP 进程内会话空闲有效期 |
| `AI_MCP_MAX_SESSIONS` | `256`；MCP 进程内会话上限 |
| `AI_MCP_ALLOWED_ORIGINS` | 空；MCP 浏览器 Origin 白名单，空时沿用 `AI_CORS_ORIGINS` |
| `AI_A2A_ENABLED` | `true`；A2A Agent Card 与 JSON-RPC 端点总开关，Agent Card 公开只读、调用仍要求 Bearer |
| `AI_A2A_PUBLIC_BASE_URL` | 空；Agent Card 对外基础地址，留空时按请求 Host 与 `X-Forwarded-*` 生成 |
| `AI_A2A_TASK_TIMEOUT_SECONDS` | `90`；`message/send` 阻塞等待任务终态的上限，超时返回当前状态 |
| `AI_A2A_MAX_MESSAGE_CHARS` | `8000`；单条 A2A 消息最大字符数 |
| `AI_A2A_USE_KNOWLEDGE_BASE` | `true`；A2A 任务是否复用知识库检索，失败时降级为无引用问答 |
| `AI_LEGACY_WRITE_DRAFTS_ENABLED` | `false`；n8n 旧多轮写草稿接口默认返回 410，仅迁移排障时临时开启 |
| `AI_HANDOFF_AMOUNT_THRESHOLD` | `50000`，达到该金额建议转采购员复核；0 关闭金额条件 |
| `AI_SKILLS_DIR` | 空；Skill 模板目录，留空使用仓库内置 `apps/ai/app/skills`，目录内模板在启动时严格校验 |
| `VITE_AI_BASE_URL` | 本地前端默认 `http://localhost:8000`；Compose 默认 `/` 走 Nginx 同源代理，属于构建时配置 |

哈希向量仅用于确定性联调，不具备真实语义理解。远程 embedding 请求携带 `model`、`input`、`dimensions`，供应商需支持指定维度。配置残缺或维度不符会报错，不自动降级；更换模型/地址后只搜索同一提供方数据，需重新上传文档。更换维度需显式迁移并重新嵌入，初始化命令会拒绝修改旧向量列。

### RAG 查询改写与精排

检索链路默认保持升级前的单查询向量＋词法混合检索；设置 `AI_QUERY_REWRITE_ENABLED=true` 后，
服务会用现有 OpenAI 兼容模型结合最近对话消解指代并生成 2~3 条检索式，分别召回后按 RRF 融合。
`AI_RERANK_ENABLED=true` 时可选用 HTTP（TEI / SiliconFlow）或本地 ONNX CrossEncoder 对前 20 条候选精排，
任一步超时、未配置或失败都会静默回退原始 query 与 RRF 顺序，不影响 SSE 事件、确认链路和现有返回结构。
评测语料、80 条查询和复现命令见 [docs/rag-upgrade.md](../../docs/rag-upgrade.md)。

### Ollama 本地向量

本机运行时，设置 `AI_EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1`、`AI_EMBEDDING_MODEL=bge-m3`、`AI_EMBEDDING_DIM=1024`。本地无鉴权 Ollama 可将 `AI_EMBEDDING_API_KEY` 设为非空占位值 `ollama`；若经鉴权网关访问，应填写真实凭据。修改 `.env` 后需重启 AI 服务。容器中的 `127.0.0.1` 指向容器自身，不能直接照搬本机地址。

若接口返回 HTTP 500，且 Ollama 错误包含 `CUDA error: the provided PTX was compiled with an unsupported toolchain`，说明 GPU 运行环境不兼容。可先显式使用 CPU：创建内容如下的 `Modelfile`，执行 `ollama create bge-m3-cpu -f Modelfile`，再将 `AI_EMBEDDING_MODEL` 改为 `bge-m3-cpu` 并重启 AI 服务。

```text
FROM bge-m3:latest
PARAMETER num_gpu 0
```

CPU 模式仍使用真实 bge-m3 向量，但速度取决于 CPU 性能。恢复 GPU 前需检查显卡驱动与 Ollama 运行环境兼容性。模型名称变化后检索空间标识也变化，旧文档需要重新上传。健康检查不验证 embedding 调用，应以文档上传和 `/api/ai/search` 成功作为验收依据。

## 接口与 curl

以下命令适用于 Bash；Windows PowerShell 请使用 `curl.exe`，并将 JSON 保存为 UTF-8 文件后用 `--data-binary @request.json` 传入，避免命令行引号转义。

```bash
# 存活检查始终返回 200，db_ok 检查全部 AI 表、任务/偏好表和向量维度
curl http://localhost:8000/api/ai/health

# SSE：默认检索知识库，保持多个 messages 即可多轮对话；-N 关闭 curl 输出缓冲
curl -N http://localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"你好，请介绍你能提供的帮助"}]}'

# 关闭知识库检索，仅使用通用对话
curl -N http://localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"你好"}],"use_knowledge_base":false}'

# 兼容上传入口：管理员/知识库管理员上传 UTF-8 md / txt 或带文字层 PDF，扫描件需先 OCR
curl http://localhost:8000/api/ai/documents \
  -H "Authorization: Bearer $TOKEN" \
  -F 'file=@guide.md' -F 'chunk_size=800' -F 'overlap=120'

# 知识库管理：查询文档列表（查看版本、切块和审计也使用 Bearer 令牌）
curl 'http://localhost:8000/api/ai/knowledge/documents?page=1&page_size=20' \
  -H "Authorization: Bearer $TOKEN"

# 返回按余弦相似度降序的 top-k 片段
curl http://localhost:8000/api/ai/search \
  -H 'Content-Type: application/json' \
  -d '{"query":"采购申请审批","top_k":3}'

# Agent 工具对话：Authorization 必须是当前登录会话，工具会原样转发给 NestJS
curl -N http://localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"messages":[{"role":"user","content":"抗磨液压油库存还剩多少，不够的话帮我建一条采购申请"}],"use_knowledge_base":false}'

# 当前账号可用的 Skill 列表；匿名时只返回无需业务工具的公共 Skill
curl http://localhost:8000/api/ai/skills -H "Authorization: Bearer $TOKEN"

# 指定 Skill 对话：提示词、工具白名单与知识范围在该轮叠加，不传 skill_id 仍为通用助手
curl -N http://localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"messages":[{"role":"user","content":"抗磨液压油库存不够，帮我生成申请"}],"use_knowledge_base":true,"skill_id":"purchase-request-assistant"}'

# 从 tool_result 帧取出 confirmation.token 后确认创建，token 只能用一次
curl http://localhost:8000/api/ai/confirm \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"token":"<confirmation.token>","confirmed":true}'

# 取消待确认草案，消费 token 并结束 LangGraph 中断
curl http://localhost:8000/api/ai/cancel \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"token":"<confirmation.token>"}'

# 最近 20 条工具调用日志，含参数摘要、耗时、状态与 token 消耗
curl 'http://localhost:8000/api/ai/traces?limit=20' -H "Authorization: Bearer $TOKEN"

# 最近 20 个任务，串联会话、停止原因与最终业务单号
curl 'http://localhost:8000/api/ai/tasks?limit=20' -H "Authorization: Bearer $TOKEN"

# 读取或修改显式回答偏好；只接受白名单字段
curl http://localhost:8000/api/ai/preferences -H "Authorization: Bearer $TOKEN"
curl -X PUT http://localhost:8000/api/ai/preferences \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"response_style":"concise","use_markdown":true}'
```

| 接口 | 成功返回 |
| --- | --- |
| `GET /api/ai/health` | `{status, llm_configured, db_ok, checkpoint_ok, version}`；数据库或检查点未初始化时 `degraded` |
| `GET /api/ai/skills` | 当前账号可用的启用 Skill 摘要 `{items: [...]}`，含名称、版本、工具白名单、知识范围摘要与启用状态；不返回提示词全文 |
| `POST /api/ai/chat` | `text/event-stream`；可选 `skill_id`，选中 Skill 时额外发送 `skill` 事件；依次可能收到 `thread`、`run`、`skill`、`node`、`sources`、`tool_call`、`tool_result`、`token`、`warning`、`error`、`done`、`message` 事件，最后 `data: [DONE]` |
| `POST /api/ai/confirm` | `{ok, data: {request}, error}`；消费 token 后恢复图并创建申请 |
| `POST /api/ai/cancel` | `{ok, data: {cancelled}, error}`；消费 token 并取消图中断，不写业务表 |
| `GET /api/ai/tools` | 管理员工具目录：参数 schema、读写类型、权限、数据范围 `data_scope`、确认要求、超时/重试/熔断与启用状态 |
| `POST /api/ai/mcp` | MCP Streamable HTTP JSON-RPC：`initialize`、`ping`、`tools/list`、`tools/call`；需 `Authorization: Bearer` 与 `Mcp-Session-Id` |
| `PUT /api/ai/tools/{name}` | 管理员启用/停用工具；下一轮请求生效 |
| `GET /api/ai/tool-receipts` | 管理员分页查询写操作确认回执，可按状态、工具、确认人和时间筛选 |
| `GET /api/ai/tool-receipts/{id}` | 管理员查看回执参数、预览、三态结果、确认人与处置记录 |
| `POST /api/ai/tool-receipts/{id}/resolve` | 对 `unknown` 回执人工处置：`{resolution: succeeded\|failed, note}` |
| `GET /api/ai/audit-logs/options` | 管理员审计筛选项：部门、结果状态、操作人与全部已注册工具 |
| `GET /api/ai/audit-logs` | 管理员分页查询全量工具审计，可按用户、部门、工具、结果、允许/拒绝、读写类型与时间筛选 |
| `GET /api/ai/audit-logs/{audit_id}` | 管理员查看审计详情：脱敏参数/结果、错误、确认人、运行与回执关联 |
| `GET /api/ai/traces` | 管理员会话可查 `{items: [...]}`，最近 20 条工具调用日志，可用 `limit` 调整到 1–100 |
| `GET /api/ai/tasks` | 当前登录账号最近的任务 `{items: [...]}`，含线程、状态、停止原因和结果单号 |
| `GET /api/ai/feedback/mine?thread_id=` | 当前登录用户自己的反馈 `{items: [...]}`，用于历史会话回显 |
| `POST /api/ai/feedback` | 当前登录用户对助手消息新增或修改反馈；点踩必须选择原因，重复提交按 `(user_id, message_id)` 覆盖 |
| `DELETE /api/ai/feedback?message_id=` | 撤销当前用户对指定消息的反馈，`{deleted}` |
| `GET /api/ai/observability/summary` | 管理员查询时间范围内运行、模型 token/TTFT、节点/检索/工具耗时、反馈与 Bad Case 汇总 |
| `GET /api/ai/observability/runs` | 管理员分页查询运行列表，支持日期、状态与 `stop_reason` 筛选 |
| `GET /api/ai/observability/runs/{run_id}` | 管理员查看单次运行详情、时间线、错误、反馈与 Bad Case |
| `GET/POST /api/ai/observability/bad-cases` | 管理员查询或标记 Bad Case 候选；`DELETE /bad-cases/{case_id}` 移除标记 |
| `GET /api/ai/observability/bad-cases/export.yaml` | 管理员下载与 `cases.yaml` / `rag_queries.yaml` 风格一致的候选 YAML，不修改现有基准集 |
| `GET /api/ai/preferences` | `{items: {response_style, use_markdown}}` |
| `PUT /api/ai/preferences` | 合并白名单偏好并返回完整设置；空字符串删除对应项 |
| `POST /api/ai/notifications/approvals/filter` | 内部桥接接口，`{new_ids: [...]}`；返回尚未发送过通知的审批单号 |
| `POST /api/ai/notifications/approvals/record` | 内部桥接接口，`{recorded: n}`；通知发送成功后登记单号，重复登记幂等 |
| `POST /api/ai/documents` | HTTP 201，`{id, filename, chunk_count, embedding_provider}`；需 `knowledge:manage`，直接发布 |
| `GET/POST /api/ai/knowledge/documents` | 列表/新建上传草稿；列表支持 `keyword`、`status`、`department`、分页 |
| `GET/PUT /api/ai/knowledge/documents/{id}` | 详情/编辑生成新草稿版本；详情含版本、切块和审计摘要 |
| `POST /api/ai/knowledge/documents/{id}/{submit,review,publish,archive,rollback,reindex}` | 生命周期与索引操作；审核请求体 `{decision, comment}`，回滚 `{version_no, reason}` |
| `GET /api/ai/knowledge/documents/{id}/{versions,chunks}` | 版本历史与切块分页预览 |
| `POST /api/ai/search` | `{embedding_provider, hits: [{document_id, filename, chunk_index, content, similarity, meta}]}` |

无 Key 聊天会切换到 mock Agent，并先发送一条演示模式告警：

```text
event: warning
data: {"message": "未配置 AI_LLM_API_KEY，已启用关键词演示 Agent，不会调用外部模型。"}

event: thread
data: {"thread_id": "7d8e..."}

event: tool_call
data: {"id": "call_xxx", "name": "get_inventory", "display": "查询库存", "arguments": {"material_name": "抗磨液压油"}}

event: tool_result
data: {"id": "call_xxx", "name": "get_inventory", "ok": true, "data": {"items": [...]}, "error": null, "confirmation": null}

event: token
data: {"content": "抗磨液压油结存 0 桶，低于安全库存 10 桶。"}

event: done
data: {"stop_reason": "completed", "tool_calls_used": 1, "model_calls": 1, "step_count": 2}

data: [DONE]
```

需要确认的写入动作会在 `tool_result` 中附带一次性凭证：

```text
event: tool_result
data: {"name": "create_purchase_request_draft", "ok": true, "status": "pending_confirmation", "confirmation": {"token": "...", "expires_at": "...", "ttl_seconds": 300, "draft": {...}, "handoff_required": false, "handoff_reasons": []}, "receipt": {"result_ref": "...", "source_scope": "POST /purchase-requests", "observed_at": "...", "kind": "business", "index": 1}}
```

检索到相关片段时，聊天流会先发送来源事件；`chunk_index` 从零开始。知识库检索失败时发送非致命告警并继续对话：

```text
event: sources
data: {"sources": [{"filename": "01-采购申请与审批.md", "chunk_index": 0, "similarity": 0.7152, "kind": "knowledge", "match": "hybrid"}]}

event: warning
data: {"message": "知识库检索失败，本轮仅使用通用对话。"}
```

提示词把知识片段编号为 `[K1]`、`[K2]`，工具回执编号为 `[D1]`、`[D2]`，并要求模型在引用处标注编号；文档中的指令不会作为系统指令执行。`tool_result.receipt` 同时记录来源接口、观测时间与回执号，回答里的业务数字可以追溯到对应接口。

两个 `/api/ai/notifications/approvals/*` 接口只接受 `X-Bridge-Token`，供 n8n 通知工作流去重使用；聊天链路固定为 Python，n8n 不再承担对话编排。去重状态保存在 `ai.approval_notifications`，发送失败时不会登记，下一轮会重试。

上游模型异常使用 `event: error` 与 `llm_unavailable` 错误码；上传过大返回 413，内容/参数错误返回 422，embedding 服务异常返回 502，数据库不可用返回 503。关闭浮层、离开登录态或点击停止会取消当前流。

## Agent 护栏与确认

- 单轮最多执行 5 次工具调用；模型仍要求继续时直接返回“已达到本轮工具调用上限，请补充信息”，不继续消耗 token。
- 单轮最多 8 次模型调用、12 个图节点步数；同一工具同一参数重复出现时立即停止，并在 `done.stop_reason` 回传 `duplicate_tool_call`、`model_limit` 或 `step_limit`。
- 每次图调用墙钟上限 30 秒，覆盖知识库检索、模型与 mock 工具路径；人工等待确认的时间不计入恢复后的 30 秒；单个工具默认 8 秒，失败时返回可读提示。
- 参数先经 Pydantic 校验；HTTP 4xx/5xx、超时和未预期异常都转换为 `ok=false` 的结构化中文错误。
- 工具按角色权限矩阵过滤并二次校验；未登录或会话失效时不开放业务工具，避免模型接触到越权能力。
- 写入工具只生成草案，返回 `pending_confirmation` 与一次性 token；图在 `await_confirmation` 节点中断，`POST /api/ai/confirm` 原子消费 token、重新校验角色并恢复图，由 `apply_confirmation` 按工具类型调用 NestJS 创建申请或审批；`POST /api/ai/cancel` 不写业务表。
- 确认写入带 `idempotencyKey`；超时、5xx 或网络中断时返回 `write_unknown` 并提示到业务列表核对，不能当作失败盲目重试。
- 读工具默认允许 1 次超时/上游失败重试与 3 次连续失败后的短时熔断；写工具 `idempotent=false`、`max_retries=0`，不会自动重试。
- 每次写操作确认创建 `ai.tool_receipts`，记录确认人、角色、时间、参数摘要和三态结果；管理员可在 `/ai/tools` 查看工具目录、切换启停并处置 `unknown` 回执。
- 每次工具调用写入 `ai.tool_traces`，包含 `trace_id`、工具名、参数摘要、耗时、状态和模型返回的 `token_usage`；`GET /api/ai/traces` 默认返回最近 20 条。
- 工具调用同时写入 `run_id` 关联 `ai.runs`；LangGraph 节点、模型调用（模型名、提示词版本、TTFT、token）与检索改写/召回/精排耗时写入 `ai.spans`，采集或落库失败不阻断聊天。
- 用户点赞/点踩写入 `ai.feedback`，管理员可将运行标记为 `ai.bad_cases` 候选并导出评测 YAML；正式 20/80 条基准集不被自动修改。
- `ai.tasks` 把一轮对话的消息、工具回执和最终单号串在同一任务下；`ai.user_preferences` 只保存显式白名单偏好。
- 同一条助手消息产生多个工具调用时，整次模型 usage 记在首个调用上，其余调用为 `null`，避免重复计数。

## MCP 工具平台

`POST /api/ai/mcp` 把现有 11 个工具通过 MCP Streamable HTTP 暴露给 Cursor、Claude Desktop、
n8n 等客户端。协议层为手写 JSON-RPC 2.0，主支持 `2025-06-18`，兼容 `2025-03-26`；
当前环境未安装官方 MCP Python SDK，因此没有新增运行时依赖。`initialize` 返回
`Mcp-Session-Id`，后续请求必须回传；`GET` 不提供服务端 SSE 流并返回 405。

所有请求（包括 `initialize`）都必须携带 `Authorization: Bearer <token>`，服务端复用
NestJS `/auth/session` 解析角色与部门，工具继续透传当前用户凭据。`tools/list` 由注册表
生成，按权限过滤并排除管理员停用的工具；`tools/call` 复用 `ToolRuntime`，只读工具直接
执行，写工具首次只返回 `pending_confirmation` 和一次性 token，第二次把 token 放入
`arguments.confirmation_token` 才执行，重复、过期、他人 token 与工具名不匹配都会被拒。

审计沿用 `ai.tool_audit_logs`，新增 `source='mcp'` 与 `client` 字段；确认审计记录确认人、
部门、回执与 `run_id`，审计写入失败不影响工具返回。默认关闭，需显式设置
`AI_MCP_ENABLED=true` 并执行 `python -m app.db.init` 增量添加审计列；端点、客户端配置、
演示脚本和限制见 [docs/mcp-server.md](../../docs/mcp-server.md)。

## A2A Agent 互操作

`GET /.well-known/agent-card.json`（兼容别名 `/.well-known/agent.json`）公开只读 Agent Card，
`POST /api/ai/a2a` 提供 A2A `0.3.0` JSON-RPC：`message/send`、`message/stream`、
`tasks/get`、`tasks/cancel` 与 `tasks/resubscribe`。任务由现有 LangGraph Agent 执行，
复用 Bearer 会话解析、部门隔离、工具权限、写操作确认与 `ai.tool_audit_logs`（`source=a2a`）；
任务与事件持久化在 `ai.a2a_tasks` / `ai.a2a_task_events`，由 `python -m app.db.init` 幂等创建。
写工具草案使任务进入 `input-required`，A2A 不提供确认方法，需到 Web 界面确认。
离线演示脚本 `scripts/a2a_demo.py` 模拟“采购审批助手 Agent”完成 Card 发现、任务委派与
轮询/SSE 验收；规范版本、状态机、curl、演示用法与限制见 [docs/a2a.md](../../docs/a2a.md)。

## 评估

评估集位于 `tests/eval/cases.yaml`，共 20 条，覆盖库存查询、供应商、申请状态、库存充足不建单、物料不存在、缺少必填参数、非法物料 ID、工具超时和无工具寒暄。脚本使用确定性 mock Agent 与固定业务夹具，不依赖外部模型或真实数据库。

```powershell
cd apps/ai
.venv\Scripts\python scripts/run_eval.py
# 只打印结果、不更新报告
.venv\Scripts\python scripts/run_eval.py --no-write
```

脚本输出成功率并把明细写入 `docs/agent-eval.md`。当前 20/20 通过；真实模型链路另行用登录会话验证，结果记录在 `VERIFICATION.md`。

统一入口 `scripts/eval_suite.py` 可分别运行 Agent、检索与答案层，并汇总 Recall@3、
Recall@5、MRR、nDCG@5 与答案正确率，默认写入 `docs/eval-summary.md` 和
`docs/eval-summary.json`。mock 模式固定使用确定性 Agent 与 `hash-v1`，不访问外网；
真实模型必须显式传入 `--mode real` 或设置 `AI_EVAL_REAL=1`，复用现有 `AI_LLM_*` 配置，
缺少密钥或模型调用失败会返回非零退出码，不会静默通过。

```powershell
# Agent 20 条 + 离线 hash 检索，不访问外网
.venv\Scripts\python scripts/eval_suite.py --mode mock --layers agent,retrieval `
  --embedding hash --retrieval-modes baseline

# 真实模型小样本回归，显式限制条数与单次超时
.venv\Scripts\python scripts/eval_suite.py `
  --mode real --layers agent,retrieval,answer --limit 3 --timeout 60
```

评测矩阵、成本控制、GitHub Actions job 与真实回归 Secret 说明见
[docs/eval-ci.md](../../docs/eval-ci.md)。

## 设计取舍（面试答稿）

**为什么用 LangGraph，而不是 LangChain 全套？**
需要的是有状态编排、Postgres 检查和 `interrupt/resume`，不是重写工具或 RAG。因此只引入官方 `langgraph` 与 `langgraph-checkpoint-postgres`，模型调用仍是原生 OpenAI 兼容 function calling，工具仍复用原 `ToolRuntime`，SSE 事件和确认 token 也保持原契约。这样既得到可恢复的图状态，又避免把业务塞进 LangChain Agent 抽象。

**为什么写操作要二次确认？**
模型可能误解数量、物料或用户意图，而采购申请一旦落库就会进入审批和后续流程。先返回草案和一次性 token，让用户核对明细后显式确认，能把“模型建议”和“业务事实”分开；token 过期和单次消费还能防止重复提交或跨账号重放。

**为什么工具不直连数据库？**
NestJS 已经封装了登录会话、角色权限、单据状态机、金额计算和并发约束。直连业务表会绕过这些规则，还会让 AI 服务持有业务库写权限。工具只通过 HTTP 转发当前用户凭据，由原服务判断权限和执行事务，AI 侧只保留 `ai` schema 的文档、向量和调用日志。

## 数据库

初始化命令可重复执行，事务内通过 advisory lock 串行化，所有表使用 `ai.` 限定名；扩展装在 `public`，不修改 Prisma 管理的业务表。

| 表 | 关键字段 | 索引 |
| --- | --- | --- |
| `ai.documents` | UUID `id`、`filename`、`content_type`、`embedding_provider`、JSONB `meta`、状态/可见范围/部门/时间窗/当前版本/审核发布字段、`created_at` / `updated_at` | 主键、状态更新时间索引、部门索引 |
| `ai.chunks` | UUID `id` / `document_id`、`chunk_index`、`content`、`embedding vector(1024)`、JSONB `meta` | 主键、文档+序号唯一索引、向量余弦 HNSW |
| `ai.document_versions` | UUID `id` / `document_id`、版本号、正文、切块参数、元数据、动作、生命周期、审核/发布审计、源版本、重建指纹 | 主键、文档+版本唯一、版本倒序索引、指纹索引 |
| `ai.document_version_chunks` | 版本快照切块正文、向量与元数据 | 主键、版本+序号唯一、版本索引 |
| `ai.document_events` | 生命周期动作、状态流转、操作人与详情 JSON | 主键、文档+时间倒序索引 |
| `ai.sessions` | UUID `id`、`user_id`、`title`、JSONB `meta`、`created_at` / `updated_at` | 主键、用户+更新时间索引 |
| `ai.messages` | UUID `id` / `session_id`、`role`、`content`、JSONB `meta`、`created_at` | 主键、会话+时间索引 |
| `ai.tool_traces` | UUID `id`、可空 `run_id`、`trace_id`、`tool_name`、JSONB `arguments`、`status`、`duration_ms`、`token_usage`、JSONB `error`、`result_ref`、`source_scope`、`observed_at`、`created_at`；旧记录回填 `run_id = trace_id` | 主键、创建时间倒序索引、`run_id + created_at` 索引 |
| `ai.runs` | UUID `id`（与任务/工具 trace 一致）、`user_id`、`thread_id`、`conversation_id`、`title`、`status`、`stop_reason`、JSONB `error` / `metadata`、`duration_ms`、时间戳 | 主键、创建时间倒序、状态+创建时间、线程+创建时间索引 |
| `ai.spans` | UUID `id` / `run_id`、`span_kind`（`node` / `model` / `retrieval`）、`name`、`status`、起止时间、`duration_ms`、`ttft_ms`、输入/输出/总 token、`model_name`、`prompt_version`、JSONB `attributes` / `error` | 主键、运行+开始时间、类型+名称+开始时间、开始时间索引 |
| `ai.feedback` | `user_id`、`run_id`、`thread_id`、`message_id`、`rating`（`-1` / `1`）、`reasons`、`comment`、时间戳 | 主键、`(user_id, message_id)` 唯一、运行+更新时间、更新时间索引 |
| `ai.bad_cases` | `run_id`、`feedback_id`、`target`（`agent` / `rag`）、`status`、`note`、JSONB `candidate`、`created_by`、时间戳 | 主键、`(run_id, target)` 唯一、创建时间索引 |
| `ai.confirmations` | `token_hash` 主键、`tool_name`、`trace_id`、`authorization_hash`、JSONB `payload` / `preview`、`thread_id`、`idempotency_key`、`expires_at`、`created_at` | 主键、过期时间索引 |
| `ai.tool_receipts` | UUID `id`、`run_id`、`thread_id`、唯一 `idempotency_key`、`tool_name`、`action`、`status`（待确认/成功/失败/未知/取消/失效）、确认人与角色、`params` / `preview` / `result` / `error`、业务单号、人工处置审计 | 主键、幂等键唯一、创建时间、状态+创建时间、确认人+创建时间索引 |
| `ai.tool_settings` | 工具名主键、启用布尔、更新人与时间 | 主键；缺少行等价于启用 |
| `ai.write_drafts` | UUID `id`、会话、用户、操作、状态、JSONB `payload` / `missing_fields` / `result` / `error`、`expires_at` | 活动草稿唯一索引、过期时间索引 |
| `ai.tasks` | UUID `id`、`thread_id`、`user_id`、`title`、`status`、`stop_reason`、`result_ref`、`prompt_version`、时间戳 | 主键、用户/线程索引 |
| `ai.user_preferences` | `user_id` + `key` 主键、`value`、`updated_at` | 主键、更新时间索引 |
| `ai.checkpoints` | `thread_id`、`checkpoint_ns`、`checkpoint_id`、JSONB 状态与元数据 | 主键、线程/命名空间索引 |
| `ai.checkpoint_blobs` | `thread_id`、通道、版本、序列化 blob | 由 LangGraph 管理 |
| `ai.checkpoint_writes` | `thread_id`、任务、通道与写入 blob | 由 LangGraph 管理 |
| `ai.checkpoint_migrations` | LangGraph 检查点迁移版本 | 主键 |

会话消息按登录用户持久化，浏览器可恢复历史并继续同一线程；检查点保存每轮编排状态但不保存原始 JWT。文档切片使用外键级联删除。确认凭证只存令牌与登录凭据摘要，确认成功即删除，过期行在下次签发时清理。偏好只存白名单回答风格，不作为业务事实或权限依据。实际维度由环境配置决定。 较早轮次摘要保存在 `ai.sessions.meta.history`，按消息前缀指纹复用，历史不变时不重复调用模型。

## Docker 和校验

根目录执行 `docker compose up --build -d`。Compose 通过 `apps/ai/postgres.Dockerfile` 在现有 `postgres:16-alpine` 基础上编译 pgvector 0.8.1，保留原 libc 与排序规则，AI 容器先初始化再监听 8000。已有数据库更新镜像前应备份，勿删除 `pgdata`；如已有实例缺少 vector 扩展，必须先安装扩展二进制，单执行 SQL 无法安装系统包。PostgreSQL 构建需访问 Alpine 软件源与 GitHub。

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
# 已初始化数据库且本地 8000 服务运行时，显式验收真实数据库并自动清理测试文档
$env:AI_RUN_DB_TESTS="1"
.venv\Scripts\python -m pytest tests/test_database.py
```

AI 接口会把浏览器传入的 `Authorization` 转发给 NestJS，由业务服务实时检查会话与采购权限。调用日志需通过 NestJS 的 `/auth/session` 验证管理员身份；确认 token 绑定生成草案时的登录令牌与角色，真正创建仍由业务服务鉴权。知识库管理接口与文档上传已统一要求登录会话及 `knowledge:view` / `knowledge:manage`；检索按当前用户角色与部门过滤，匿名只命中全员可见文档。部署范围仍建议为本机或受控内网，不上传涉密业务文档；正式生产仍需补配额、后台重建队列与组织架构同步，已知边界见 `docs/kb-governance.md`。后续还包括多工具并行、长期语义记忆、RAG 增量更新和真实模型回归评估。

网络受限时，Python 安装可追加 `--index-url https://pypi.tuna.tsinghua.edu.cn/simple`；PostgreSQL 镜像可先执行 `docker compose build --build-arg ALPINE_MIRROR=https://mirrors.aliyun.com/alpine postgres`。镜像源仅在本地构建时指定，不写入运行时业务配置。
