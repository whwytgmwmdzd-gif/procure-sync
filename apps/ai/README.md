# AI 服务

Python 3.11+ / FastAPI / Pydantic v2，提供通用对话、采购知识库检索增强问答和 Agent 工具调用。聊天会按问题类型选择 RAG 或工具：制度类问题注入知识库片段，库存、供应商、申请状态、审批待办和建单走工具。业务数据只能通过 `services/business_api.py` 调用 NestJS HTTP 接口；本服务仅读写 PostgreSQL 的 `ai` schema，不直连采购业务表。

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
   │  GET /inventory/summary、GET /suppliers、GET /approvals/pending
   │  GET /purchase-requests/by-no/:no
   │  POST /purchase-requests（仅确认后）
   ▼
NestJS API（登录会话、角色权限、业务规则）
   │
   ▼
PostgreSQL（public 业务表 + ai.tool_traces + ai.confirmations
            + ai.checkpoints / checkpoint_blobs / checkpoint_writes）
```

图、状态字段、检查点表和中断恢复流程见 [docs/langgraph-agent.md](../../docs/langgraph-agent.md)。没有配置 `AI_LLM_API_KEY` 时自动切换到确定性 mock 决策节点：按关键词匹配固定工具序列，仍会真实调用 NestJS 接口并生成待确认草案，保证无 Key 也能演示和测试。

## 工具清单

所有参数使用 Pydantic 模型生成 JSON Schema，返回值统一为 `{"ok": true/false, "data": ..., "error": {"code","message"}}`；错误信息为模型可读中文，例如「物料『钢材』不存在，可选：抗磨液压油、深沟球轴承」。

| 工具 | 类型 | 所需权限 | 参数 | 说明 |
| --- | --- | --- | --- | --- |
| `get_inventory` | 只读，直接执行 | `inventory:read` | `material_name?` | 查物料结存、安全库存、是否低于阈值和缺口 |
| `list_suppliers` | 只读，直接执行 | `supplier:read` | `keyword?` | 列供应商及启用/停用状态 |
| `get_purchase_request_status` | 只读，直接执行 | `purchase_request:read` | `request_no` | 查申请单阶段、明细与审批记录 |
| `list_pending_approvals` | 只读，直接执行 | `approval:read` | `limit?` | 查当前审批人的待办队列，仅管理员/审批员可用 |
| `create_purchase_request_draft` | 写入，必须确认 | `purchase_request:create` | `items[]`、`supplier_id?`、`remark?` | 校验物料/供应商并生成待确认草案，不落库 |

权限矩阵位于 `app/tools/permissions.py`：`/api/ai/chat` 先用当前 `Authorization` 调 NestJS `/auth/session` 解析角色，只把该角色可用的工具声明发给模型；执行层再校验一次，模型虚构工具名也无法绕过。匿名访客仍可做知识库问答，但不会获得任何业务工具；登录校验失败时发送 `warning` 事件并按匿名处理。

采购申请模型没有供应商外键，`supplier_id` 只写入申请事由备忘，避免伪造不存在的关联。写入工具第一次执行只返回 `pending_confirmation` 和一次性 token；图在 `await_confirmation` 节点 `interrupt`，`POST /api/ai/confirm` 校验 token、账号归属与当前角色后恢复图，由 `apply_confirmation` 节点调用 NestJS 创建申请。`POST /api/ai/cancel` 消费 token 并以 `cancelled` 恢复图，不写业务表。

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
| `AI_EMBEDDING_BASE_URL` / `AI_EMBEDDING_API_KEY` / `AI_EMBEDDING_MODEL` | 三项均空使用 `hash-v1`；真实 OpenAI 兼容 embeddings 服务须全部配置 |
| `AI_EMBEDDING_DIM` | `1024`，范围 1–2000，与 `vector(N)`、HNSW 索引一致 |
| `AI_KB_TOP_K` | `3`，单轮最多注入的知识库片段数 |
| `AI_KB_MIN_SIMILARITY` | `0.45`，低于该余弦相似度的片段不进入提示词 |
| `AI_DATABASE_URL` | 优先使用此连接串，否则复用 `DATABASE_URL`，自动去掉 Prisma 的 `schema` 参数 |
| `AI_CHUNK_SIZE` / `AI_CHUNK_OVERLAP` | `800` / `120`，单位是字符，重叠必须小于块大小 |
| `AI_MAX_UPLOAD_BYTES` | `10485760`，默认最大 10 MiB，最多 2000 个片段 |
| `AI_CORS_ORIGINS` | localhost / 127.0.0.1 的 5173、8080 端口，多个来源用逗号分隔 |
| `AI_API_BASE_URL` | `http://localhost:3000/api`，Agent 工具固定访问的业务服务 |
| `AI_AGENT_MAX_TOOL_CALLS` | `5`，单轮最多工具调用次数，超限返回“请补充信息” |
| `AI_AGENT_TIMEOUT_SECONDS` | `30`，整轮对话墙钟上限，包含模型与工具耗时 |
| `AI_TOOL_TIMEOUT_SECONDS` | `8`，单个工具默认超时 |
| `AI_CONFIRM_TTL_SECONDS` | `300`，写入类工具确认 token 有效期 |
| `VITE_AI_BASE_URL` | 本地前端默认 `http://localhost:8000`；Compose 默认 `/` 走 Nginx 同源代理，属于构建时配置 |

哈希向量仅用于确定性联调，不具备真实语义理解。远程 embedding 请求携带 `model`、`input`、`dimensions`，供应商需支持指定维度。配置残缺或维度不符会报错，不自动降级；更换模型/地址后只搜索同一提供方数据，需重新上传文档。更换维度需显式迁移并重新嵌入，初始化命令会拒绝修改旧向量列。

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
# 存活检查始终返回 200，db_ok 检查五张 AI 表和向量维度
curl http://localhost:8000/api/ai/health

# SSE：默认检索知识库，保持多个 messages 即可多轮对话；-N 关闭 curl 输出缓冲
curl -N http://localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"你好，请介绍你能提供的帮助"}]}'

# 关闭知识库检索，仅使用通用对话
curl -N http://localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"你好"}],"use_knowledge_base":false}'

# 上传 UTF-8 md / txt 或带文字层的 PDF；扫描件需先 OCR
curl http://localhost:8000/api/ai/documents \
  -F 'file=@guide.md' -F 'chunk_size=800' -F 'overlap=120'

# 返回按余弦相似度降序的 top-k 片段
curl http://localhost:8000/api/ai/search \
  -H 'Content-Type: application/json' \
  -d '{"query":"采购申请审批","top_k":3}'

# Agent 工具对话：Authorization 必须是当前登录会话，工具会原样转发给 NestJS
curl -N http://localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"messages":[{"role":"user","content":"抗磨液压油库存还剩多少，不够的话帮我建一条采购申请"}],"use_knowledge_base":false}'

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
```

| 接口 | 成功返回 |
| --- | --- |
| `GET /api/ai/health` | `{status, llm_configured, db_ok, checkpoint_ok, version}`；数据库或检查点未初始化时 `degraded` |
| `POST /api/ai/chat` | `text/event-stream`，依次可能收到 `thread`、`node`、`sources`、`tool_call`、`tool_result`、`token`、`warning`、`error` 事件，最后 `data: [DONE]` |
| `POST /api/ai/confirm` | `{ok, data: {request}, error}`；消费 token 后恢复图并创建申请 |
| `POST /api/ai/cancel` | `{ok, data: {cancelled}, error}`；消费 token 并取消图中断，不写业务表 |
| `GET /api/ai/traces` | 管理员会话可查 `{items: [...]}`，最近 20 条工具调用日志，可用 `limit` 调整到 1–100 |
| `POST /api/ai/documents` | HTTP 201，`{id, filename, chunk_count, embedding_provider}` |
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

data: [DONE]
```

需要确认的写入动作会在 `tool_result` 中附带一次性凭证：

```text
event: tool_result
data: {"name": "create_purchase_request_draft", "ok": true, "status": "pending_confirmation", "confirmation": {"token": "...", "expires_at": "...", "ttl_seconds": 300, "draft": {...}}}
```

检索到相关片段时，聊天流会先发送来源事件；`chunk_index` 从零开始。知识库检索失败时发送非致命告警并继续对话：

```text
event: sources
data: {"sources": [{"filename": "01-采购申请与审批.md", "chunk_index": 0, "similarity": 0.7152}]}

event: warning
data: {"message": "知识库检索失败，本轮仅使用通用对话。"}
```

提示词把片段编号为 `[1]`、`[2]`，并要求模型在引用处标注编号；文档中的指令不会作为系统指令执行。

上游模型异常使用 `event: error` 与 `llm_unavailable` 错误码；上传过大返回 413，内容/参数错误返回 422，embedding 服务异常返回 502，数据库不可用返回 503。关闭浮层、离开登录态或点击停止会取消当前流。

## Agent 护栏与确认

- 单轮最多执行 5 次工具调用；模型仍要求继续时直接返回“已达到本轮工具调用上限，请补充信息”，不继续消耗 token。
- 每次图调用墙钟上限 30 秒，覆盖知识库检索、模型与 mock 工具路径；人工等待确认的时间不计入恢复后的 30 秒；单个工具默认 8 秒，失败时返回可读提示。
- 参数先经 Pydantic 校验；HTTP 4xx/5xx、超时和未预期异常都转换为 `ok=false` 的结构化中文错误。
- 工具按角色权限矩阵过滤并二次校验；未登录或会话失效时不开放业务工具，避免模型接触到越权能力。
- 写入工具只生成草案，返回 `pending_confirmation` 与一次性 token；图在 `await_confirmation` 节点中断，`POST /api/ai/confirm` 原子消费 token、重新校验角色并恢复图，由 `apply_confirmation` 调用 NestJS 创建申请；`POST /api/ai/cancel` 不写业务表。
- 每次工具调用写入 `ai.tool_traces`，包含 `trace_id`、工具名、参数摘要、耗时、状态和模型返回的 `token_usage`；`GET /api/ai/traces` 默认返回最近 20 条。
- 同一条助手消息产生多个工具调用时，整次模型 usage 记在首个调用上，其余调用为 `null`，避免重复计数。

## 评估

评估集位于 `tests/eval/cases.yaml`，共 20 条，覆盖库存查询、供应商、申请状态、库存充足不建单、物料不存在、缺少必填参数、非法物料 ID、工具超时和无工具寒暄。脚本使用确定性 mock Agent 与固定业务夹具，不依赖外部模型或真实数据库。

```powershell
cd apps/ai
.venv\Scripts\python scripts/run_eval.py
# 只打印结果、不更新报告
.venv\Scripts\python scripts/run_eval.py --no-write
```

脚本输出成功率并把明细写入 `docs/agent-eval.md`。当前 20/20 通过；真实模型链路另行用登录会话验证，结果记录在 `VERIFICATION.md`。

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
| `ai.documents` | UUID `id`、`filename`、`content_type`、`embedding_provider`、JSONB `meta`、`created_at` | 主键 |
| `ai.chunks` | UUID `id` / `document_id`、`chunk_index`、`content`、`embedding vector(1024)`、JSONB `meta` | 主键、文档+序号唯一索引、向量余弦 HNSW |
| `ai.sessions` | UUID `id`、JSONB `meta`、`created_at` | 主键 |
| `ai.messages` | UUID `id` / `session_id`、`role`、`content`、JSONB `meta`、`created_at` | 主键、会话+时间索引 |
| `ai.tool_traces` | UUID `id`、`trace_id`、`tool_name`、JSONB `arguments`、`status`、`duration_ms`、`token_usage`、JSONB `error`、`created_at` | 主键、创建时间倒序索引 |
| `ai.confirmations` | `token_hash` 主键、`tool_name`、`trace_id`、`authorization_hash`、JSONB `payload` / `preview`、`thread_id`、`expires_at`、`created_at` | 主键、过期时间索引 |
| `ai.checkpoints` | `thread_id`、`checkpoint_ns`、`checkpoint_id`、JSONB 状态与元数据 | 主键、线程/命名空间索引 |
| `ai.checkpoint_blobs` | `thread_id`、通道、版本、序列化 blob | 由 LangGraph 管理 |
| `ai.checkpoint_writes` | `thread_id`、任务、通道与写入 blob | 由 LangGraph 管理 |
| `ai.checkpoint_migrations` | LangGraph 检查点迁移版本 | 主键 |

会话两张表为后续持久化预留；当前消息由浏览器内存携带，检查点保存每轮编排状态但不保存原始 JWT。文档切片使用外键级联删除。确认凭证只存令牌与登录凭据摘要，确认成功即删除，过期行在下次签发时清理。实际维度由环境配置决定。

## Docker 和校验

根目录执行 `docker compose up --build -d`。Compose 通过 `apps/ai/postgres.Dockerfile` 在现有 `postgres:16-alpine` 基础上编译 pgvector 0.8.1，保留原 libc 与排序规则，AI 容器先初始化再监听 8000。已有数据库更新镜像前应备份，勿删除 `pgdata`；如已有实例缺少 vector 扩展，必须先安装扩展二进制，单执行 SQL 无法安装系统包。PostgreSQL 构建需访问 Alpine 软件源与 GitHub。

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
# 已初始化数据库且本地 8000 服务运行时，显式验收真实数据库并自动清理测试文档
$env:AI_RUN_DB_TESTS="1"
.venv\Scripts\python -m pytest tests/test_database.py
```

AI 接口仍是开发联调接口；工具调用会把浏览器传入的 `Authorization` 转发给 NestJS，由业务服务实时检查会话与采购权限。调用日志需通过 NestJS 的 `/auth/session` 验证管理员身份；确认 token 绑定生成草案时的登录令牌与角色，真正创建仍由业务服务鉴权。聊天与文档接口尚未统一鉴权，部署范围应为本机或受控内网，不上传涉密业务文档。正式业务开放需补文档归属与检索权限、配额和审计。后续还包括多工具并行、对话记忆、RAG 增量更新和真实模型回归评估。

网络受限时，Python 安装可追加 `--index-url https://pypi.tuna.tsinghua.edu.cn/simple`；PostgreSQL 镜像可先执行 `docker compose build --build-arg ALPINE_MIRROR=https://mirrors.aliyun.com/alpine postgres`。镜像源仅在本地构建时指定，不写入运行时业务配置。
