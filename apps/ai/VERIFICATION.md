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
- Agent 已有 4 个白名单工具、5 次调用上限、30 秒整轮超时、8 秒工具超时和一次性确认 token；多工具并行、对话记忆、工具权限矩阵和确认凭证共享存储尚未实现。
- 评估集为确定性 mock 场景，尚未建立真实模型召回率、回答正确性、提示注入、性能和额度评估。
- 原有未提交的 RAG/知识库改动已先单独提交为 `1133f18`，Agent 改动在其后作为干净增量提交。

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
