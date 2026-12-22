# 第零阶段升级基线

- 盘点日期：2026-12-22
- 仓库：`https://github.com/whwytgmwmdzd-gif/procure-sync.git`
- 分支：`main`
- 代码基线 HEAD：`618928bafee381f037ac280b3d876f3e890d0c17`
- 说明：本文档在代码基线之后单独提交，因此分支最终 HEAD 会比上面的代码基线多一个文档提交。

## 阶段目标

本阶段只做未提交改动的安全收口、按主题提交、推送 `main` 并固化可复现的升级基线。未删除、回退或改写 owner 已有改动，未停止或重启 API、AI、Web、n8n 与数据库服务。

## 现有能力

### 采购业务

- 采购流程覆盖物料申请、审批、询价、报价、订单、入库、发票、付款七个阶段。
- 供应商、物料、采购申请、询价、报价、订单、库存、发票和付款均提供查询、创建、修改或删除接口，并按单据状态和引用关系校验。
- 库存支持结存、待入库、预计结存、安全库存和建议申请量；入库与订单状态在同一事务中切换，避免重复入库。
- 发票与付款支持部分付款、余额校验和状态回算；已付款或存在后续引用的单据不能随意删除。
- 人员与角色支持按钮级权限。当前内置 11 个角色、55 项权限编码，管理员权限自动全量放行。
- 审批中心提供待办、记录、通过和驳回；禁止自审，驳回后可修改重提。
- `/api/docs` 提供 NestJS Swagger 文档，并配置 Bearer 鉴权调试。

### AI 服务

- `apps/ai` 使用 Python 3.11+、FastAPI、Pydantic v2 和 LangGraph，聊天主链路固定为 `AI_AGENT_BACKEND=python`。
- LangGraph 图包含 6 个节点：`prepare`、`decide`、`tools`、`await_confirmation`、`apply_confirmation`、`finalize`。
- 当前注册 10 个 Agent 工具：库存、库存流水、供应商、采购申请状态、订单、报价、发票、付款、待审批和采购申请草稿。
- 采购申请写入先生成待确认草稿，用户确认后才调用 NestJS；确认 token 一次性消费，支持取消、过期和跨账号拒绝。
- 会话支持持久化历史、历史列表/详情/删除、稳定线程 UUID 和 LangGraph Postgres 检查点恢复。
- 支持白名单回答偏好、任务记录、工具调用 trace、SSE 事件、知识库来源和告警持久化。
- 通用写操作草稿状态机保留在 FastAPI，覆盖供应商批量、物料批量和采购单创建三类操作，写入前必须显式确认。

### RAG 知识库

- PostgreSQL + pgvector，向量维度默认 1024，HNSW 余弦索引。
- 检索采用向量 + 词法混合检索，使用 RRF 合并；向量阈值默认 `0.45`，词法通道使用独立阈值。
- 默认返回 `top_k=3`，提示词上下文总字符上限 6000。
- 文档按 800 字符切分、120 字符重叠；支持 md、txt、pdf。
- 无真实 embedding 配置时使用 `hash-v1` 确定性哈希向量，仅用于本地联调，不会静默切换到远程提供方。
- `docs/knowledge-base/` 保留 6 份中文业务制度文档和 1 份上传说明。

### Web 前端

- Vue 3 + `<script setup lang="ts">` + Element Plus，统一明暗主题、按钮尺寸、卡片、表格、弹窗和移动端规则。
- 路由共 17 条，包含 16 个功能页和 404：登录、独立 AI 问答、采购协同中心、工作台、供应商、物料、物料选项配置、人员管理、采购申请、询价、报价、审批、订单、库存、发票、付款。
- 首页为白色一屏仪表盘，独立于后台侧栏；后台按当前账号权限过滤菜单和路由。
- AI 助手支持独立页、历史会话、工具过程、来源引用、确认卡片、停止生成、Markdown 表格和滚动锁。

### Docker 与 n8n

- `docker-compose.yml` 提供 PostgreSQL/pgvector、API、Web 与 AI 主栈。
- `docker-compose.n8n.yml` 提供本地 n8n 与专用 AI 容器。
- `docker-compose.n8n-server.yml` 支持已有 n8n 服务器通过外部网络 `procure-sync_default` 访问主栈。
- 当前只启用一个 n8n 工作流 `procure-approval-notify`：每 30 分钟查询待审批、去重、发送通知并登记。
- 通知渠道支持 `generic`、`wecom`、`dingtalk`；`N8N_NOTIFY_WEBHOOK_URL` 为空时跳过发送。
- 原 n8n 聊天工作流已取消发布并归档到 `n8n/workflows/archive/`，聊天链路不再经过 n8n。

## 基线验证结果

| 项目 | 结果 | 说明 |
| --- | --- | --- |
| AI 单元测试 | 通过 | `72 passed, 7 skipped`，跳过项为需显式开启的真实数据库验收 |
| AI 静态检查 | 通过 | `ruff check .` 全部通过 |
| Agent 评估 | 通过 | 20/20，成功率 100%，报告写入 `docs/agent-eval.md` |
| API 类型检查 | 通过 | `pnpm --filter api lint` |
| API 生产构建 | 受阻 | `prisma generate` 因运行中的服务锁定 Windows 查询引擎 DLL 返回 `EPERM` |
| Web 类型检查 | 通过 | `pnpm --filter web lint` |
| Web 生产构建 | 通过 | 存在 ECharts 与 Three.js 分包大于 500 kB 的警告 |
| Compose 配置 | 通过 | 主栈、n8n 本地栈、n8n 服务器栈均通过 `docker compose config --quiet` |
| 差异检查 | 通过 | `git diff --check` 无空白错误 |

### 复现命令

```powershell
# AI
cd apps/ai
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe scripts/run_eval.py

# API
pnpm --filter api lint
pnpm --filter api build

# Web
pnpm --filter web lint
pnpm --filter web build

# Compose
docker compose -f docker-compose.yml config --quiet
docker compose -f docker-compose.n8n.yml config --quiet
docker compose -f docker-compose.n8n-server.yml config --quiet
```

## 已知缺口与风险

- API 生产构建尚未完成。`prisma generate` 需要替换运行中的 Windows 查询引擎 DLL，当前服务持有文件锁；应在允许停服或改用临时工作目录时补跑 `pnpm --filter api build`。
- 7 个 AI 数据库用例默认跳过，本次未重新写入真实数据库。需要在专用测试库设置 `AI_RUN_DB_TESTS=1`，并确认运行中的 AI 服务与测试库隔离。
- 真实模型、真实向量服务和 n8n 通知渠道本次未重新做端到端回归；测试与评估主要使用 mock 和固定夹具。
- 20 条评估集没有覆盖全部 10 个工具，报价、订单、发票、付款、库存流水等工具仍需补评估样例。
- 通用写操作草稿状态机已保留，但默认 LangGraph 工具注册表尚未暴露供应商、物料和采购单写工具；对应 n8n 聊天链路已归档，Web 当前不能通过默认 Agent 完成这三类写入。
- Web 构建的 ECharts 与 Three.js 分包超过 500 kB，低端设备和弱网首屏性能尚未验证。
- AI 文档权限、完整生产审计、检查点按天清理和备份策略仍未实现。
- `docker-compose.n8n-server.yml` 依赖外部网络 `procure-sync_default` 和部署机现有 n8n 凭据，换环境后需要重新核对网络与凭据 ID。

## 未纳入版本控制的文件

以下内容保持未提交，未删除、未移动：

| 路径 | 原因 |
| --- | --- |
| `.codex-build/` | 本地构建、部署辅助脚本、哈希校验和临时压缩包 |
| `procure-sync-deploy-20261217.tar.gz` | 历史部署压缩包 |
| `procure-sync-deploy-20261218-latest.tar.gz` | 历史部署压缩包 |
| `procure-sync-deploy.tar.gz` | 大体积部署压缩包 |
| `.env`、`apps/ai/.env` | 本地环境变量，可能包含真实密钥 |
| `node_modules/`、`dist/`、`.venv/`、`__pycache__/`、`.pytest_cache/`、`.ruff_cache/` | 依赖、构建产物和本地缓存 |
| 本地 n8n 数据卷 | 运行数据、账号和加密密钥，不属于源码 |

本次没有发现 `logs/`、临时截图或临时导出进入提交候选。
