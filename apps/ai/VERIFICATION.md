# AI 服务验收记录（2026-12-03）

## 变更清单

| 文件 | 作用 |
| --- | --- |
| `apps/ai/pyproject.toml` | Python 3.11+ 依赖、ruff、pytest 配置 |
| `apps/ai/app/main.py` / `__main__.py` | FastAPI 依赖生命周期、CORS、Windows Selector 启动 |
| `apps/ai/app/config.py` | 环境配置、Prisma URL 兼容、容器路径适配 |
| `apps/ai/app/routers/api.py` | health、chat SSE、documents、search 四接口 |
| `apps/ai/app/schemas/api.py` | 带中文说明的请求/响应契约 |
| `apps/ai/app/services/embedding.py` | 哈希和 OpenAI 兼容 embedding 提供方 |
| `apps/ai/app/services/documents.py` | md/txt/pdf 提取、切分、事务写入和余弦检索 |
| `apps/ai/app/services/business_api.py` | 后续业务工具只经 NestJS HTTP 读取的边界 |
| `apps/ai/app/db/connection.py` / `init.py` | 连接池和独立 ai schema 幂等初始化 |
| `apps/ai/app/**/__init__.py` | Python 包职责说明 |
| `apps/ai/tests/test_ai.py` / `test_database.py` | 无 Key、流式错误、向量/上传边界和显式数据库验收 |
| `apps/ai/Dockerfile` / `postgres.Dockerfile` | Python 非 root 运行镜像、保留 Alpine 基础的 pgvector 构建 |
| `apps/web/src/api/ai.ts` | fetch SSE 增量解析、错误处理与取消 |
| `apps/web/src/components/ai-assistant.vue` | 最简浮层、多轮输入、流式输出与停止按钮 |
| `apps/web/src/App.vue` | 登录后的首页/后台统一挂载浮层 |
| `apps/web/Dockerfile` / `nginx.conf` | AI 地址构建参数、同源 SSE 代理 |
| `docker-compose.yml` | AI 端口/环境、数据库构建与依赖 |
| `.env.example` / `.gitignore` / `.dockerignore` | 配置样例与 Python 本地文件排除 |
| `README.md` / `AGENTS.md` / `apps/ai/README.md` | 启动、接口、目录与中文注释规范 |

## 构建和界面

- `pnpm install` 通过，未新增 Node 依赖。
- `pnpm --filter web build` 通过；已有图表/三维分包仍有大于 500 kB 的 Vite 提示。
- `pnpm --filter api build` 通过；第一次因原有 API 进程占用 Prisma DLL 失败，确认占用属于本仓库后停止该进程、完成生成/编译并恢复 API；健康检查为 `ok/up`。
- `pnpm lint`、`ruff check apps/ai`、`compileall apps/ai/app` 通过。
- Python 单元测试 10 项通过；上游使用 MockTransport 验证多轮与增量，无真实外部 Key。
- `docker compose config --quiet` 通过；AI 镜像构建成功，Python 3.11 容器内导入应用成功。
- 浏览器复用现有 127.0.0.1 登录会话，首页/后台均显示浮层；390×844 下无横向溢出，浮层宽 358、高 590、右边界 374。
- 真实无 Key 请求在浮层显示中文配置错误；模拟逐段流验证文字累加、停止按钮触发 AbortSignal 并恢复输入。模拟 fetch 已恢复，测试标签已关闭。

## HTTP 与数据库

无 Key 的 curl 实际响应为 HTTP 200 / `text/event-stream`：

```text
data: {"error": {"code": "llm_not_configured", "message": "未配置 AI_LLM_API_KEY，请配置模型后重试。"}}

data: [DONE]
```

health 实际返回 HTTP 200：

```json
{"status":"ok","llm_configured":false,"db_ok":true,"version":"0.1.0"}
```

上传实际返回 HTTP 201：

```json
{"id":"504873c6-863c-4dd3-9fee-7fa14edf5e9c","filename":"procurement-guide.md","chunk_count":1,"embedding_provider":"hash-v1:1024"}
```

查询 `{"query":"采购申请审批","top_k":1}` 实际返回 HTTP 200：

```json
{"embedding_provider":"hash-v1:1024","hits":[{"document_id":"504873c6-863c-4dd3-9fee-7fa14edf5e9c","filename":"procurement-guide.md","chunk_index":0,"content":"采购申请审批后发起询价，供应商报价选标后生成采购订单。","similarity":0.5685352683067322,"meta":{"characters":27}}]}
```

- 同一现有 PostgreSQL 实例启用 `vector 0.8.1`，连续运行初始化成功。
- `ai.documents`：UUID 主键、filename、content_type、embedding_provider、meta JSONB、created_at。
- `ai.chunks`：UUID 主键、document_id 外键、chunk_index、content、embedding vector(1024)、meta JSONB；文档+序号唯一索引和 `chunks_embedding_cosine_idx` HNSW 余弦索引。
- `ai.sessions`：UUID 主键、meta JSONB、created_at。
- `ai.messages`：UUID 主键、session_id 外键、role 检查约束、content、meta JSONB、created_at；`messages_session_created_idx`。
- 实测 schema 中恰好四张表、七个索引，数据库集成加单元测试共 **13 passed**。Markdown、TXT、含文字 PDF 均上传成功；空文件拒绝、维度冲突拒绝、Windows 异步握手通过。
- 验证后 `ai.documents` / `ai.chunks` 均为 0；public 的 users / purchase_requests / stock_movements 验证前后均为 1。
- Python 3.11 AI 镜像在 Compose 网络中执行初始化和默认启动命令成功，映射 18000 的容器 health 同样返回 ok；验收容器随后清理。
- pgvector 在与原实例相同的 `postgres:16-alpine` 临时构建容器中编译成功，扩展文件安装到现有实例，无需停库或更换数据卷。仓库 PostgreSQL Dockerfile 使用同一组编译命令；完整 `docker compose build postgres` 因构建网络下载缓慢中止，未宣称完整 Compose 镜像部署已验收。后续重建数据库容器须使用仓库的新 PostgreSQL Dockerfile，普通旧镜像不包含扩展二进制。

## Agent 工具调用层（2026-12-04）

- `python -m app.db.init` 幂等执行成功，AI schema 由 4 张表扩展为 5 张表，新增 `ai.tool_traces` 与创建时间倒序索引；health 返回 `status=ok, db_ok=true, llm_configured=true`。
- 无 Key 单元链路：`tests/test_agent.py` 覆盖 schema 生成、参数校验、业务 404、工具超时、确认 token 单次消费，以及“查库存 → 生成草案 → 确认创建”完整三步；第二次确认返回 `confirmation_expired`。
- 真实模型（本机 OpenAI 兼容网关）实测“列出供应商”：模型发起 `list_suppliers`，工具返回 3 家供应商，随后流式输出中文表格。
- 真实模型实测“抗磨液压油库存还剩多少，不够的话帮我建一条采购申请”：`get_inventory` 返回结存 0、安全库存 10、缺口 10；模型继续调用 `create_purchase_request_draft`，返回 `pending_confirmation` 与一次性 token，未落库。
- 用同一登录令牌调用 `POST /api/ai/confirm` 后创建 `PR-20261204120135-927`（草稿、10 桶、金额 0）；再次使用同一 token 返回 `confirmation_expired`。验证后删除该测试申请与对应 4 条 trace，未污染业务数据。
- `GET /api/ai/traces` 返回真实调用日志：`list_suppliers`、`get_inventory`、`create_purchase_request_draft`（pending_confirmation）、`create_purchase_request_draft`（confirmed），耗时 19–60 ms，token_usage 分别为 1308 / 1345 / 1705，确认记录无模型 usage。
- 20 条评估集在当前 mock 实现下 20/20 通过，报告写入 `docs/agent-eval.md`；覆盖物料不存在、库存充足不建单、缺少必填参数、非法物料 ID、工具超时。

## 验证边界

- 当前 AI 接口用于本机/受控内网联调；工具把浏览器 `Authorization` 转发给 NestJS，由业务服务判断权限。日志查询新增管理员会话校验，聊天与文档接口尚未统一鉴权，文档所有权与检索权限仍未实现。
- 哈希向量仅验证完整链路，真实 embedding 质量未评估；真实模型工具调用已用本机网关验证一次，未做多模型、多轮回归。
- RAG 批量灌库、增量更新已具备检索注入，文档管理与增量同步尚未实现。
- Agent 已有 5 个白名单工具、5 次调用上限、30 秒整轮超时、8 秒工具超时和一次性确认 token；角色权限矩阵与确认凭证共享存储已于 2026-12-07 补齐，多工具并行与对话记忆仍未实现。
- 评估集为确定性 mock 场景，尚未建立真实模型召回率、回答正确性、提示注入、性能和额度评估。
- 原有未提交的 RAG/知识库改动已先单独提交为 `1133f18`，Agent 改动在其后作为干净增量提交。

## 工具权限矩阵与共享确认存储（2026-12-07）

- `app/tools/permissions.py` 定义权限点与角色映射：`admin`、`approver` 拥有 `approval:read`，普通角色按申请人能力处理；匿名会话得到空权限集。
- `/api/ai/chat` 用当前 `Authorization` 调 NestJS `/auth/session` 解析角色，只把可用工具声明发给模型；`ToolRuntime.execute` 再校验一次，越权调用返回 `forbidden_tool` 且不会触达业务接口。会话校验设 3 秒独立超时，失败时降级为通用问答。
- 新增只读工具 `list_pending_approvals`，调用 NestJS `/approvals/pending`，作为权限矩阵的首个差异化能力。
- `ai.confirmations` 增加 `token_hash` 主键、`authorization_hash`、payload/preview、`expires_at` 与过期索引；令牌和登录凭据只存 SHA-256 摘要，`DELETE ... RETURNING` 保证单次消费。`POST /api/ai/confirm` 会重新读取角色后再创建申请。
- `python -m app.db.init` 幂等执行成功，AI schema 由 5 张表扩展为 6 张表；health 返回 `status=ok, db_ok=true, llm_configured=true`。
- `ruff check .` 通过；单元测试 23 passed、4 skipped；`AI_RUN_DB_TESTS=1` 时数据库用例 4 passed，其中两个 `ConfirmationStore` 实例共享连接池，验证跨实例消费、账号不匹配拒绝、重复消费失效和过期拒绝。
- 真实管理员会话实测“查询当前待审批的采购申请”：SSE 依次返回 `tool_call`、`tool_result`、`token`，工具名为 `list_pending_approvals`，无 `forbidden` 与登录告警。
- 匿名会话实测通用问答仍返回 200 与 `token` 流；无可用工具时请求体省略 `tools` 字段，避免部分兼容网关拒绝空数组。
- 未验证：真实普通角色账号的 HTTP 链路、审批待办业务数据正确性、浏览器端工具卡片展示（本轮未改前端）。

## LangGraph 编排与检查点（2026-12-09）

- 新增 `apps/ai/app/agent/`：`graph.py` 装配 `prepare → decide → tools → await_confirmation → apply_confirmation → finalize`，`state.py` 定义可序列化状态，`nodes.py` 复用原 `ToolRuntime` 与业务工具。
- 官方 `langgraph 0.6.11`、`langgraph-checkpoint-postgres 2.0.25` 已安装到开发虚拟环境；`pyproject.toml` 声明 `langgraph>=0.6,<1` 与 `langgraph-checkpoint-postgres>=2,<3`。
- `AsyncPostgresSaver` 使用独立连接池和 `search_path=ai`，实测创建 `ai.checkpoints`、`ai.checkpoint_blobs`、`ai.checkpoint_writes`、`ai.checkpoint_migrations` 四张表，未写入 public schema。
- 真实 PostgreSQL 用例 `test_langgraph_checkpoint_persists_in_ai_schema_and_resumes`：先跑到人工确认中断，关闭连接池，再新建连接池和编译图实例恢复，成功创建申请且只写入一次；测试后删除自身检查点行。
- 单元图测试覆盖正常模型工具链、工具失败、确认中断、确认恢复、取消不写入、同一 completed thread 的下一轮、5 次工具上限和无 Key 演示链路；`MemorySaver` 测试不依赖外网。
- `pytest`：30 passed、5 skipped；`ruff check .` 通过；20 条评估集 20/20 通过。显式数据库用例新增 1 项并单独通过。
- SSE 契约保留 `token`、`tool_call`、`tool_result`、`sources`、`warning`、`error` 与 `[DONE]`；新增旧前端可忽略的 `thread`、`node` 事件，确认卡片仍从 `tool_result.confirmation` 取得 token。
- `/api/ai/confirm` 现在消费 token、复检角色并恢复图，由 `apply_confirmation` 调用 NestJS 创建；`/api/ai/cancel` 消费 token 后以 `cancelled` 恢复图，不写业务表。旧版无 `thread_id` 的凭证保留直接创建兼容路径。
- 未验证：真实模型在 LangGraph 下的完整回归、浏览器端多轮 `thread` 事件联调、检查点保留/清理策略、低端设备性能和多工具并行。

## 会话持久化与历史恢复（2026-12-16）

- `ai.sessions` 增加 `user_id`、`title`、`updated_at` 和用户更新时间索引；`ai.messages` 继续保存 user/assistant 消息及 `sources`、`warning` 等 JSON 元数据，旧匿名会话不会出现在登录账号历史中。
- 新增 `ConversationStore` 和 `GET/DELETE /api/ai/conversations` 接口；列表、详情、删除均先通过当前 Bearer Token 调 NestJS `/api/auth/session`，不能跨账号读取或删除。
- `/api/ai/chat` 首次返回的 `thread` 事件与会话 UUID 一致，后续轮次复用同一 UUID；n8n 分支继续把它转换成稳定 `threadId`，使 `Postgres Chat Memory` 在页面刷新后恢复上下文。
- 用户消息在本轮流开始前保存，助手消息在发送 `[DONE]` 前保存；客户端中止、超时或异常时也会尽力落库。连续相同用户问题的重试不会重复写入，一次性确认 Token 不持久化。
- `ruff` 通过；单元测试 `42 passed, 7 skipped`，新增接口隔离、登录校验、聊天落库顺序和真实数据库会话存取用例；Web 与 API 生产构建、Compose 配置校验通过。
- 未验证：真实浏览器刷新后的历史恢复、普通账号之间的界面级隔离、n8n execution 中的新会话 `threadId` 记录，以及历史会话删除后的旧 n8n 记忆清理策略。

## 可靠性、任务回执与检索硬化（2026-12-22）

- 写入确认新增 `idempotencyKey`；业务侧 `purchase_requests.idempotency_key` 加唯一索引，重复提交返回原单。确认超时、5xx 或网络中断统一返回 `write_unknown`，提示到业务列表核对。
- LangGraph 新增模型调用上限 8、图步数上限 12、重复工具调用指纹拦截和 `done` 事件；`done` 回传 `stop_reason`、工具次数、模型次数与步数。
- 新增 `ai.tasks` 串联线程、消息、工具回执与最终单号；`ai.tool_traces` 补 `result_ref`、`source_scope`、`observed_at`。知识片段标 `[K1]`、业务回执标 `[D1]`，来源分层展示。
- 模型调用迁入 `app/llm` 适配器端口，提示词迁入 `app/prompts` 并带版本；`ai.tasks.prompt_version` 记录当轮版本。
- 文档支持 `version`、`effective_from`、`sha256`，检索按生效期过滤；`pg_trgm` 词法召回与向量结果使用 RRF 融合，扩展不可用时回退纯向量。
- 新增订单、报价、发票、付款、库存流水只读工具；实际会话 `permissions` 优先映射 AI 工具权限。转人工条件扩展为金额、缺价、重复物料、明细过多和数量异常。
- 新增 `GET/PUT /api/ai/preferences` 与 `ai.user_preferences`，只保存 `response_style`、`use_markdown` 白名单偏好，并在系统提示中生效。
- 验证：`ruff check apps/ai` 通过；AI 测试 `60 passed, 7 skipped`；评估集 `20/20`；API `tsc --noEmit` 与 Web `vue-tsc --noEmit` 通过；`python -m app.db.init` 成功，实测 `ai.tasks`、`ai.user_preferences` 可查询。
- 未验证：真实模型对新增五个业务工具和多轮偏好的完整回归、100 条以上列表的服务端筛选、偏好设置的前端入口与浏览器联调。

## 对话历史窗口与摘要压缩（2026-12-22）

- `/chat` 进入图前按 `AI_CHAT_MAX_MESSAGES`（默认 16）和 `AI_CHAT_MAX_CHARS`（默认 12000）裁剪历史，窗口以用户消息开头。
- 被移出的较早轮次压缩成摘要，按会话写入 `ai.sessions.meta.history`；用前缀指纹复用缓存，历史未变化时不重复调用模型。
- 摘要走统一 `ChatAdapter.complete_chat`，超时由 `AI_CHAT_SUMMARY_TIMEOUT_SECONDS`（默认 6 秒）控制；失败时退回确定性截取摘要，不阻塞问答。
- 摘要只注入 system 提示，`ai.messages` 仍保存完整历史；n8n 后端只裁剪消息，不额外调用摘要模型。
- 验证：`pytest tests/test_history.py tests/test_conversations.py` 为 `11 passed`；全量 `pytest` 为 `69 passed, 7 skipped`；`ruff check app tests` 通过。
- 未验证：真实模型下的滚动摘要质量、接近 30000 字符的单条消息，以及浏览器端长会话实测。

## 聊天切回 Python 与 n8n 通知单一化（2026-12-22）

- `.env` 改为 `AI_AGENT_BACKEND=python`，`docker-compose.n8n.yml` 显式注入同一默认值；实测容器内 `Settings().agent_backend` 为 `python`，`/api/ai/chat` 返回 `thread`、`token` 和 Python 分支独有的 `done` 事件，未出现 `n8n_failed`。
- n8n 数据卷中只保留 `procure-approval-notify` 一个已发布工作流；`procure-assistant-webhook`、原生 Agent 和 Web Bridge 三个聊天工作流全部取消发布，JSON 归档到 `n8n/workflows/archive/`。
- 新增 `ai.approval_notifications` 与两个内部桥接接口：`/api/ai/notifications/approvals/filter`、`/api/ai/notifications/approvals/record`，只接受 `X-Bridge-Token`。
- 通知工作流实测：桩服务返回 1 条待审批时完整执行「登录 -> 查询 -> 去重 -> 摘要 -> 发送 -> 登记」；第二次执行在「无新待审批」结束，桩服务计数不增加，确认持久化去重生效。
- 验证：`ruff check app tests` 通过；通知专项测试 `3 passed`；全量 AI 测试 `72 passed, 7 skipped`；`/api/ai/health` 返回 `status=ok`；n8n 工作流状态查询 `active_total=1`。
- 未验证：真实通知渠道（企业微信/钉钉/邮件）的最终到达效果，以及 `N8N_NOTIFY_WEBHOOK_URL` 为空时的长期静默跳过是否符合验收预期。

## RAG 查询改写、精排与检索评测（2026-12-22）

- 新增 `app/services/query_rewrite.py`：复用现有 OpenAI 兼容 `ChatAdapter`，结合最近 4 条历史做指代消解并生成 2~3 条检索式；JSON 解析兼容代码围栏和尾部多余对象，超时、未配置、HTTP 异常或输出非法时静默回退原始 query。
- 新增 `app/services/rerank.py`：`Reranker` 协议、HTTP 精排（SiliconFlow / TEI 双协议重试）和本地 ONNX CrossEncoder；对前 20 条候选精排取 Top K，失败、超时或模型缺失时回退 RRF 并记录 `WARNING` 日志。
- `app/services/rag.py` 在阈值过滤前后分别复用多查询 RRF 与精排；开关关闭时只调用一次原混合检索，`AI_KB_TOP_K`、`AI_KB_MIN_SIMILARITY`、`LEXICAL_MIN_SIMILARITY`、`sources` 字段与 SSE 事件保持不变。
- 新增 `corpus.yaml`（36 份新制度 + 6 份现有知识库，共 42 份，带版本/生效时间/部门元数据）和 `rag_queries.yaml`（80 条查询：单轮 40、关键词 15、多轮 15、跨文档 10；46 条带参考要点）；`rewrite_cache.json` 保存真实模型改写结果，使 rewrite/full 离线可复现。
- 新增 `scripts/rag_eval.py` 与 `scripts/rag_answer_eval.py`：内存索引复用 `_merge_hits` / `merge_ranked_lists`，支持 baseline / rewrite / rerank / full；指标为 Recall@3、Recall@5、MRR、nDCG@5。

检索实测（Windows 本机，向量 `bge-m3-cpu` 1024 维，改写 `custom/mimo-v2.6-flash` 缓存，精排 `Xenova/bge-reranker-base` INT8 ONNX；42 份文档 / 49 个片段 / 80 条查询）：

| 模式 | Recall@3 | Recall@5 | MRR | nDCG@5 |
| --- | --- | --- | --- | --- |
| baseline | 0.9375 | 0.9563 | 0.9213 | 0.9234 |
| rewrite | 0.9437 | 0.9625 | 0.9587 | 0.9441 |
| rerank | 0.9500 | 0.9688 | 0.9479 | 0.9455 |
| full | 0.9750 | 0.9938 | 0.9490 | 0.9540 |

- 多轮指代 Recall@3 从 baseline 0.7333 提升到 full 0.9333；跨文档 rewrite-only 出现稀释（0.9000→0.7500），rerank/full 恢复到 0.9000。
- 答案正确率：24 条平衡抽样中完成 23 条（q052 评判超时），baseline 20/23（87.0%），full 21/23（91.3%）；full 更好 8 条、baseline 更好 2 条、平局 13 条。回答与评判使用同一模型，存在自偏好和位置偏差。
- 离线基础评测已验证可强制 `--embedding hash` 运行，不依赖外网；真实向量与精排模型均来自本机缓存，模型权重不入库。
- 验证：`ruff check .` 通过；`pytest` 为 `94 passed, 7 skipped`；`python scripts/rag_eval.py --modes baseline,rewrite,rerank,full` 生成 `docs/rag-eval.md`；`python scripts/rag_answer_eval.py --limit 24` 生成 `docs/rag-answer-eval.md`。
- 未验证：HTTP 精排对真实 TEI / SiliconFlow 服务的成功率与鉴权；生产 PostgreSQL + pgvector 下多查询并发召回的执行计划；本地 CrossEncoder 在低端 CPU 和高并发下的延迟；改写与精排未接入 n8n 分支。

## MCP Server 工具平台（2026-12-23）

- 新增 `app/mcp/` 手写 JSON-RPC 2.0 协议层与进程内会话仓库，`POST /api/ai/mcp` 支持 `initialize`、`notifications/initialized`、`ping`、`tools/list`、`tools/call`；主支持 `2025-06-18`，兼容 `2025-03-26`，`GET` 无服务端 SSE 流时返回 405。
- `tools/list` 由 `app/tools/registry.py` 与 Pydantic JSON Schema 生成，按当前用户权限过滤并排除管理员停用工具；`tools/call` 复用 `ToolRuntime`，只读工具直接执行，写工具首次只返回 `pending_confirmation` 与一次性 token，第二次携带 `arguments.confirmation_token` 才进入现有确认写入链路。
- `ToolContext` 新增 `source`/`client`，`ai.tool_audit_logs` 新增 `source`/`client` 列；确认审计 `action=confirm_write` 记录确认人、部门、回执与 `run_id`，审计写入失败不影响工具返回。
- mock 演示脚本 `scripts/mcp_demo.py` 在临时端口启动 mock 业务与临时 MCP 实例：`tools/list` 返回 11 个工具，库存与供应商工具成功；写工具首次草案未落库，确认后 mock 业务写入 1 次并返回 `PR-MCP-DEMO-001`；重放 token 返回 `confirmation_expired`；5 条审计全部 `source=mcp`，`ok=true`、`audit_ok=true`、退出码 0。
- 验证：`ruff check .` 通过；`pytest` 为 `147 passed, 7 skipped`（新增 MCP 9 项）；20 条 mock 评估 `20/20`；hash-v1 检索 Recall@3/5、MRR、nDCG@5 分别为 0.4313/0.4313/0.4313/0.4281，四项 0.40 阈值通过；三套 `docker compose config --quiet` 通过；临时 PostgreSQL 库连续执行两次 `python -m app.db.init` 均成功，验证 `tool_audit_logs.source/client` 与 `tool_audit_source_created_idx` 后删除临时库。
- 未验证：未重启运行中的 8000 AI 服务，未在 Cursor / Claude Desktop 真实界面完成连接与工具调用；live 模式真实写库确认需部署后使用受控账号执行；管理页暂未展示 `source/client` 列。

## A2A Agent 互操作闭环（2026-12-23）

- 采用 A2A `0.3.0`：Agent Card 位于 `GET /.well-known/agent-card.json`（兼容别名
  `/.well-known/agent.json`），JSON-RPC 位于 `POST /api/ai/a2a`，实现 `message/send`、
  `message/stream`、`tasks/get`、`tasks/cancel` 与 `tasks/resubscribe`。
- 新增 `app/a2a/` 协议层、Card 生成、任务仓储、进程内事件总线、后台执行器与路由；
  `ai.a2a_tasks` / `ai.a2a_task_events` 由 `python -m app.db.init` 幂等创建，任务状态、消息、
  产物、事件序号与时间完整落库，终态任务不能被迟到事件覆盖。
- 执行复用现有 `stream_agent`（LangGraph、工具、RAG）与 NestJS `/auth/session` 鉴权；工具
  审计写入 `ai.tool_audit_logs` 并标记 `source='a2a'`、`client`，任务以 `run_id`/`thread_id`
  串联 `ai.runs`。任务默认仅创建者可见，管理员或 `data:all-departments` 可跨账号查看；
  未认证 401 `-32010`、越权 403 `-32011`、未知任务 `-32001`、未知方法 `-32601`。
- 写工具草案使任务进入 `input-required`，一次性确认 token 从任务、产物与 SSE 中剥离；
  A2A 不提供确认方法，需到 Web 界面确认，避免外部 Agent 绕过人工门禁。
- 演示脚本 `scripts/a2a_demo.py` 默认在随机端口启动隔离实例（mock Agent + 内存任务 + 假
  NestJS 业务），两种模式均实测通过：`message/send` + `tasks/get` 轮询和 `message/stream`
  SSE 都从 `working` 到 `completed`，产物包含 `执行提示`（明确标注 mock）、`get_inventory`
  的 `工具结果 · 查询库存` 与 `助手回复`「抗磨液压油：结存 1桶，安全库存 10桶，建议申请
  9桶」，退出码 0。
- 验证：`ruff check app tests scripts` 通过；`pytest` 为 `159 passed, 8 skipped`（新增 A2A
  12 项）；真实数据库单测 `test_a2a_task_persistence_and_event_replay` 在连续两次
  `initialize()` 后 `1 passed`；20 条 mock 评估 `20/20`；hash-v1 检索
  Recall@3/5、MRR、nDCG@5 为 `0.4313/0.4313/0.4313/0.4281`，四项 0.40 阈值通过；
  `docker compose config --quiet` 通过。
- 未验证：未重启运行中的 8000 AI 服务（该实例仍是旧代码，未加载 A2A）；真实模型委派、
  真实数据库与跨实例 SSE、浏览器型 A2A 客户端、push notification 与多跳编排未做验收。
