# AI 服务

Python 3.11+ / FastAPI / Pydantic v2，提供通用对话和采购知识库检索增强问答。业务数据只能通过 `services/business_api.py` 调用 NestJS HTTP 接口；本服务仅读写 PostgreSQL 的 `ai` schema。当前没有注册或执行 Agent 工具，聊天只注入检索片段，不直接查询采购业务表。

## 本地启动

在根目录复制 `.env.example` 为 `.env`，数据库需为 PostgreSQL 16 且安装 pgvector。无任何模型 Key 时也可启动、上传和搜索；聊天会返回明确的 SSE 配置错误。

```powershell
cd apps/ai
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m app.db.init
.venv\Scripts\python -m app
```

Linux/macOS 使用 `.venv/bin/python`。也可使用 `uv venv --python 3.11`、`uv pip install -e ".[dev]"`、`uv run python -m app.db.init` 与 `uv run python -m app`。本地入口监听 127.0.0.1:8000，并在 Windows 上为 psycopg 配置 Selector 事件循环；Linux 可直接执行 `uvicorn app.main:app --host 0.0.0.0 --port 8000`。配置读取顺序为根目录 `.env`、工作目录 `.env`、进程环境变量；后者优先。初始化必须单独执行，普通启动不自动建表。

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
| `AI_API_BASE_URL` | `http://localhost:3000/api`，未来工具固定访问的业务服务 |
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
# 存活检查始终返回 200，db_ok 检查四张 AI 表和向量维度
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
```

| 接口 | 成功返回 |
| --- | --- |
| `GET /api/ai/health` | `{status, llm_configured, db_ok, version}`；数据库未初始化时 `degraded` |
| `POST /api/ai/chat` | `text/event-stream`，可先收到 `sources` 引用帧，再收到 OpenAI `choices[].delta.content` 帧，最后 `data: [DONE]` |
| `POST /api/ai/documents` | HTTP 201，`{id, filename, chunk_count, embedding_provider}` |
| `POST /api/ai/search` | `{embedding_provider, hits: [{document_id, filename, chunk_index, content, similarity, meta}]}` |

无 Key 聊天示例：

```text
data: {"error": {"code": "llm_not_configured", "message": "未配置 AI_LLM_API_KEY，请配置模型后重试。"}}

data: [DONE]
```

检索到相关片段时，聊天流会在模型增量之前发送来源事件；`chunk_index` 从零开始：

```text
data: {"type": "sources", "sources": [{"filename": "01-采购申请与审批.md", "chunk_index": 0, "similarity": 0.7152}]}
```

知识库检索失败时发送非致命告警并继续通用对话：

```text
data: {"type": "warning", "message": "知识库检索失败，本轮仅使用通用对话。"}
```

提示词把片段编号为 `[1]`、`[2]`，并要求模型在引用处标注编号；文档中的指令不会作为系统指令执行。

上游模型异常使用 `llm_unavailable` 错误帧；上传过大返回 413，内容/参数错误返回 422，embedding 服务异常返回 502，数据库不可用返回 503。关闭浮层、离开登录态或点击停止会取消当前流。

## 数据库

初始化命令可重复执行，事务内通过 advisory lock 串行化，所有表使用 `ai.` 限定名；扩展装在 `public`，不修改 Prisma 管理的业务表。

| 表 | 关键字段 | 索引 |
| --- | --- | --- |
| `ai.documents` | UUID `id`、`filename`、`content_type`、`embedding_provider`、JSONB `meta`、`created_at` | 主键 |
| `ai.chunks` | UUID `id` / `document_id`、`chunk_index`、`content`、`embedding vector(1024)`、JSONB `meta` | 主键、文档+序号唯一索引、向量余弦 HNSW |
| `ai.sessions` | UUID `id`、JSONB `meta`、`created_at` | 主键 |
| `ai.messages` | UUID `id` / `session_id`、`role`、`content`、JSONB `meta`、`created_at` | 主键、会话+时间索引 |

会话两张表为后续持久化预留；当前消息由浏览器内存携带，不落库。文档切片使用外键级联删除。实际维度由环境配置决定。

## Docker 和校验

根目录执行 `docker compose up --build -d`。Compose 通过 `apps/ai/postgres.Dockerfile` 在现有 `postgres:16-alpine` 基础上编译 pgvector 0.8.1，保留原 libc 与排序规则，AI 容器先初始化再监听 8000。已有数据库更新镜像前应备份，勿删除 `pgdata`；如已有实例缺少 vector 扩展，必须先安装扩展二进制，单执行 SQL 无法安装系统包。PostgreSQL 构建需访问 Alpine 软件源与 GitHub。

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
# 已初始化数据库且本地 8000 服务运行时，显式验收真实数据库并自动清理测试文档
$env:AI_RUN_DB_TESTS="1"
.venv\Scripts\python -m pytest tests/test_database.py
```

目前四个 AI 接口是开发联调接口，没有接入业务会话鉴权；部署范围应为本机或受控内网，不上传涉密业务文档。正式业务开放需补 API 会话校验、文档归属与检索权限、配额和审计，保持原采购权限由 NestJS 执行。后续还包括 RAG 灌库/增量更新、检索上下文注入、Agent 工具白名单与调用确认、检索质量及模型输出评估。

网络受限时，Python 安装可追加 `--index-url https://pypi.tuna.tsinghua.edu.cn/simple`；PostgreSQL 镜像可先执行 `docker compose build --build-arg ALPINE_MIRROR=https://mirrors.aliyun.com/alpine postgres`。镜像源仅在本地构建时指定，不写入运行时业务配置。
