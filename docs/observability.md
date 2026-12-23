# AI 运行观测、用户反馈与 Bad Case 回流

本文说明采购协同 AI 助手的自建运行观测链路、指标口径、管理接口、页面入口以及 Bad Case 回流流程。
实现不引入 OpenTelemetry 或 Langfuse，沿用 FastAPI、PostgreSQL `ai` schema 与现有 Vue 管理端体系。
观测采集只在内存累计，运行结束后一次性落库；任何采集或落库异常都只记录服务端日志，不影响聊天主流程。
工具调用全量审计与部门行级规则见 [docs/access-control.md](access-control.md)。

## 数据模型

所有观测表都位于 `ai` schema，由 `python -m app.db.init` 幂等创建，不参与 Prisma 迁移。
`ai.a2a_tasks` 任务执行时把 A2A task id 作为 `run_id`、`a2a:<task id>` 作为
`thread_id`，因此外部 Agent 委派的任务仍可在本页按运行追溯。

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `ai.runs` | 单轮对话的统一运行记录 | UUID `id` 与任务 ID、工具 `trace_id` 一致；`user_id`、`thread_id`、`conversation_id`、`title`、`status`、`stop_reason`、`error`、`metadata`、`duration_ms`、`created_at` / `updated_at` / `finished_at`；按创建时间、状态与线程建索引 |
| `ai.spans` | 节点、模型与检索时间线 | UUID `id`、`run_id` 外键级联删除、`span_kind`（`node` / `model` / `retrieval`）、`name`、`status`、`started_at` / `ended_at`、`duration_ms`、`ttft_ms`、`input_tokens` / `output_tokens` / `total_tokens`、`model_name`、`prompt_version`、`attributes`、`error`；按运行开始时间、类型名称与开始时间建索引 |
| `ai.tool_traces` | 既有工具调用日志 | 新增可空 `run_id` 与索引；升级时旧记录回填 `run_id = trace_id`；新写入同时写 `run_id` 和 `trace_id`，滚动升级期间旧代码仍可写入 |
| `ai.feedback` | 当前用户对助手消息的反馈 | `user_id`、`run_id`、`thread_id`、`message_id`、`rating`（`1` / `-1`）、`reasons text[]`、`comment`、`created_at` / `updated_at`；唯一约束 `(user_id, message_id)` 防重复，按运行与更新时间建索引 |
| `ai.bad_cases` | 管理员标记的评测候选 | `run_id`、`feedback_id`、`target`（`agent` / `rag`）、`status`、`note`、`candidate jsonb`、`created_by`；唯一约束 `(run_id, target)` 支持重复标记时覆盖更新 |

运行状态口径：

- `completed`：正常完成。
- `failed`：超时、达到步数/模型/工具上限、重复调用、写入失败或未知、模型/n8n/Agent 异常、登录失效等。
- `stopped`：用户取消（`cancelled`）或客户端断开（`client_disconnected`）。
- `waiting_confirmation`：图停在人工确认节点，停止原因为 `confirmation_pending`。
- `running`：尚未写入终态。

`ai.runs.metadata` 保存截断后的问题、回答、来源数量、告警、助手消息 ID、前后端类型等摘要，不保存完整 Authorization、原始模型提示词或完整业务明细。

## 采集点

1. **运行生命周期**：`POST /api/ai/chat` 为每轮生成 UUID，聊天 SSE 先下发 `event: run`（包含 `run_id` 与 `thread_id`），助手消息落库后下发 `event: message`（包含持久化消息 UUID）。本轮正常完成、等待确认、超时、错误或客户端断开都会在生成器的 `finally` 中写入运行终态。
2. **LangGraph 节点**：`apps/ai/app/agent/graph.py` 包装 `prepare`、`decide`、`tools`、`await_confirmation`、`apply_confirmation`、`finalize` 六个节点，记录节点耗时、状态与异常；人工确认中断标记为 `interrupted`，不算失败。
3. **模型调用**：`apps/ai/app/agent/nodes.py` 在真实模型调用结束时记录模型 span，包含模型名、提示词版本（`SYSTEM_PROMPT_SPEC,TOOL_PROMPT_SPEC`）、输入/输出/总 token、首 token 延迟（TTFT）、总耗时、状态与错误；上游超时与错误同样落 span。无 Key 的确定性 mock 模式没有模型调用，不写模型 span。
4. **检索增强**：`apps/ai/app/services/rag.py` 透传改写、召回与精排耗时；`POST /api/ai/chat` 记录 `retrieval.total`、`retrieval.rewrite`、`retrieval.search`、`retrieval.rerank` span（实际发生的阶段才记录）。检索失败会记录 `status=fallback` 的 span 并继续通用问答。
5. **工具调用**：沿用 `ai.tool_traces`，写入时带 `run_id`，详情与聚合把工具记录按时间合并进同一条运行时间线；确认类的 `pending_confirmation` / `confirmed` 视为成功状态。
6. **n8n 分支**：当 `AI_AGENT_BACKEND=n8n` 时记录 `n8n.agent` 节点 span 与桥接错误；n8n 内部工具调用不经过本服务工具运行时，因此没有模型/工具细粒度 span。
7. **确认恢复**：`POST /api/ai/confirm` 与 `POST /api/ai/cancel` 复用原 `pending.trace_id` 作为运行 ID，把确认阶段节点 span、工具 trace 与最终终态合并到同一条运行记录，耗时按两段活跃执行累加。

## API 清单

观测接口统一通过 NestJS `GET /api/auth/session` 校验当前 Bearer 会话；除反馈接口外均要求 `role=admin`，普通用户或匿名访问返回 403 / 401。数据只在 `ai` schema 内读写，不访问业务表。

### 用户反馈接口

| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `GET /api/ai/feedback/mine?thread_id=` | 当前登录用户 | 返回本人反馈，可按会话线程过滤，用于历史消息回显 |
| `POST /api/ai/feedback` | 当前登录用户 | 按 `(user_id, message_id)` 新增或覆盖；点踩必须至少选一个原因，点赞不允许带点踩原因；可关联本人运行，关联他人运行返回 403 |
| `DELETE /api/ai/feedback?message_id=` | 当前登录用户 | 撤销本人对指定消息的反馈，不影响其他用户 |

反馈原因编码固定为：`irrelevant`（答非所问）、`wrong_answer`（答案错误）、`inaccurate_citation`（引用不准）、`incomplete`（信息不全）、`other`（其他）。

### 管理员观测接口

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/ai/observability/summary?from=&to=&days=7` | 时间范围内运行、模型、token、TTFT、节点/检索/工具分布、反馈与 Bad Case 汇总；`days` 范围 1–90 |
| `GET /api/ai/observability/runs?from=&to=&days=7&status=&stop_reason=&page=&page_size=` | 分页运行列表，支持状态、日期与停止原因筛选，附带 token、span 数、工具数、反馈汇总与已标记目标 |
| `GET /api/ai/observability/runs/{run_id}` | 单次运行详情：问题/回答摘要、节点/工具/模型合并时间线、错误汇总、关联反馈与 Bad Case |
| `GET /api/ai/observability/bad-cases?target=&ids=&limit=` | 查询 Bad Case 候选，可按目标或候选 ID 过滤 |
| `POST /api/ai/observability/bad-cases` | 标记或更新运行对应的 Bad Case 候选（Agent / RAG） |
| `DELETE /api/ai/observability/bad-cases/{case_id}` | 移除候选标记，不删除原运行与反馈 |
| `GET /api/ai/observability/bad-cases/export.yaml?target=agent\|rag&ids=` | 下载候选 YAML，附件文件名带目标与日期 |

### 聊天 SSE 新增兼容事件

既有 `thread`、`sources`、`tool_call`、`tool_result`、`token`、`warning`、`error`、`done` 事件保持不变，新增：

```text
event: run
data: {"run_id": "<本轮 UUID>", "thread_id": "<线程标识>"}

event: message
data: {"id": "<助手消息数据库 UUID>"}
```

## 页面入口

- 路由：`/ai/observability`，页面组件 `apps/web/src/views/observability/ObservabilityView.vue`。
- 导航：`MainLayout.vue` 在“系统管理”分组中仅对管理员显示“AI 运行观测”，路由守卫也要求 `adminOnly`。
- 互跳：观测页顶部提供“工具清单”和“工具审计”入口，分别跳转 `/ai/tools` 与 `/ai/audit`。
- 页面内容：默认最近 7 天日期范围；顶部指标卡（对话数、成功率、平均耗时、P95、平均 TTFT、token 总量、反馈统计）；节点/工具/点踩原因分布；近期运行表格（状态、耗时、token、反馈、停止原因、Bad Case，可按状态与停止原因筛选、分页）；点击行打开详情抽屉，查看消息摘要、错误、节点/工具/模型时间线（耗时、TTFT、token）、关联反馈，并可标记/移除 Bad Case 候选、下载候选 YAML。
- AI 聊天浮层 `ai-assistant.vue` 在助手回答下提供点赞/点踩按钮；点踩弹窗可选原因（多选）与可选文字说明，支持修改、撤销与弹窗内撤销；历史会话加载时回显本人反馈。

## 指标口径

| 指标 | 口径 |
| --- | --- |
| 对话数 | 时间范围内 `ai.runs` 总数，包含等待确认、运行中与终态 |
| 成功率 | `completed / (completed + failed + stopped)`；无终态样本时为空 |
| 失败/中止率 | `(failed + stopped) / (completed + failed + stopped)`；无终态样本时为空 |
| 平均耗时 / P95 耗时 | 仅统计终态运行的 `duration_ms`；P95 使用线性插值分位数，单样本返回自身 |
| 平均 TTFT / P95 TTFT | 每个运行取最早一个带 `ttft_ms` 的模型 span，避免多轮工具调用重复统计；无模型样本时为空 |
| Token 总量 | 所有模型 span 的 `total_tokens` 之和；缺 `total_tokens` 时用输入 + 输出补算；同时汇总输入/输出 token |
| 节点/模型/检索耗时分布 | 按名称分组，输出次数、平均耗时、P95 与累计耗时，按累计耗时倒序 |
| 工具失败率 | 状态不属于 `ok`、`pending_confirmation`、`confirmed` 的调用计为失败；分布同时给出成功/失败次数与单工具失败率 |
| 反馈统计 | 时间范围内按 `ai.feedback.updated_at` 汇总点赞数、点踩数与点踩原因分布；修改后的反馈按最新更新时间归档 |
| Bad Case 数量 | 按 `ai.bad_cases.created_at` 统计 `agent` / `rag` 候选数量 |

时间范围参数以 `ai.runs.created_at` 为运行/span/工具的筛选基准；未传时默认最近 7 天，带时区或按 UTC 解释，`from` 晚于 `to` 返回 422。

## 反馈与 Bad Case 回流

1. 用户在聊天浮层对助手消息点赞或点踩（点踩填写原因与可选说明），后端按 `(user_id, message_id)` 幂等保存；同一条消息可以修改评分与原因，也可以撤销。
2. 管理员在观测页按失败状态、较长耗时、点踩反馈筛选运行，进入详情查看时间线、模型 token/TTFT、工具调用与错误。
3. 管理员对疑似问题运行点击“保存 Bad Case 标记”，选择目标评测集（`agent` / `rag`），补充备注、期望工具、期望片段或参考答案；候选写入 `ai.bad_cases`，不会修改正式评测文件。
4. 在观测页点击“导出 Agent / 导出 RAG”下载 YAML 候选，格式分别对齐 `apps/ai/tests/eval/cases.yaml`（顶层 `cases`）与 `apps/ai/tests/eval/rag_queries.yaml`（顶层 `queries`），并附带 `source_run_id`、`feedback_reasons`、`note` 便于回查。
5. 人工核对候选字段、补齐标准答案/gold 标注后，再以独立 PR 合入正式 20 条 Agent 夹具或 80 条 RAG 查询集；现有基准集不会被接口、页面或脚本自动改写。

## 迁移与应用步骤

升级前建议先备份 PostgreSQL。本次变更为纯增量：新增四张表与索引、`ai.tool_traces` 新增可空 `run_id` 并回填旧记录，不修改既有列语义；旧代码继续写 `trace_id` 也能工作，适合滚动升级。

```powershell
cd apps/ai
# 1. 备份数据库后，在原有数据库上幂等执行（不会清空数据）
.venv\Scripts\python -m app.db.init
# 2. 验证新表与列
#   ai.runs / ai.spans / ai.feedback / ai.bad_cases 存在；
#   ai.tool_traces.run_id 为可空 uuid，旧记录已回填。
# 3. 再发布新版本 AI 服务（按现有部署方式重启 AI 进程/容器才加载新接口）
```

迁移可与运行中的旧服务并存，不需要停止数据库或业务 API；只重启 AI 服务时按部署要求执行。本地临时库验证可用独立数据库设置 `AI_DATABASE_URL` 连续执行两次 `python -m app.db.init`，验证幂等与旧工具记录回填后再删除临时库。

## 局限与未完成项

- 不采集完整 prompt/回答正文、HTTP 头、原始 Authorization 或模型密钥；回答摘要只保留前 4000 字符，问题摘要前 120 字符用于标题。
- 无 Key 的 mock 模式没有真实模型调用，因此不产生模型 span，TTFT/token 指标会为空或为 0，仅节点/工具/检索记录可用。
- `AI_AGENT_BACKEND=n8n` 时只有 `n8n.agent` 节点 span，n8n 内部模型 token、TTFT 与工具耗时需在 n8n 侧查看，本服务不聚合。
- 工具 trace 仍是现有 `ai.tool_traces`，未做本地采样或持久化队列；高并发下观测写入与聊天共用连接池，但单轮只在结束时写一次，失败不影响回答。
- 当前未实现观测数据保留期/自动清理、采样率配置、告警阈值与跨运行对比；历史运行量大后需再补归档策略。
- 旧版已产生的 `ai.tool_traces` 会回填 `run_id = trace_id`，但旧记录没有对应 `ai.runs`/`ai.spans`，观测页只展示升级后的运行；旧工具日志仍可通过 `/api/ai/traces` 查看。
- 运行详情的时间线合并节点、模型、检索 span 与工具 trace；确认阶段恢复时以新的节点/工具 span 合并进同一运行，跨阶段耗时按两段活跃执行累加。
- 反馈与 Bad Case 仅记录当前登录账号与管理员身份，不做匿名反馈；管理员不能代普通用户修改反馈，只能标记运行并导出候选。
- 未做真实模型与真实数据库的端到端观测回归（本阶段使用 mock 单测与临时库迁移验证），也未在浏览器中逐页点验新增观测页，需部署后在管理员会话中复核。
