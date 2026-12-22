# LangGraph Agent 编排

本文说明 `apps/ai` 中采购助手的图编排、检查点、人工确认和 SSE 兼容边界。该层只替换原来手写的 ReAct 循环，不改变 Vue 直连 FastAPI、工具回调 NestJS 的调用方向。

## 调用方向

```text
Vue 3
  ├─ 登录、采购业务、审批、库存 → NestJS /api
  └─ AI 对话 SSE → FastAPI apps/ai /api/ai
                         ├─ LangGraph：编排、状态、确认、恢复
                         ├─ Tools：HTTP 调 NestJS，透传当前用户 Authorization
                         ├─ RAG：现有 pgvector 检索
                         └─ Checkpoint：PostgreSQL ai schema
```

`apps/ai` 不直连 `public` 下的采购业务表；库存、供应商、申请状态、审批待办和采购申请创建都通过 NestJS HTTP 接口完成。NestJS 不是 FastAPI 的父服务，也没有新增反向代理链路。

## 图结构

```text
START
  │
  ▼
prepare ──► decide ──(无工具)──► finalize ──► END
              │
              └──(有工具)──► tools ──(只读结果)──► decide
                               │
                               └──(写入草案)──► await_confirmation
                                                       │ interrupt
                                                       ▼
                                      /confirm 或 /cancel 恢复
                                                       │
                                                       ▼
                                             apply_confirmation
                                                       │
                                                       ▼
                                                   finalize ──► END
```

| 节点 | 职责 |
| --- | --- |
| `prepare` | 把窗口内的最近历史、较早轮次摘要、RAG 片段与显式偏好组装成模型消息，重置本轮计数 |
| `decide` | 调用真实模型或确定性 mock，流式产出文字与工具调用 |
| `tools` | 复用现有 `ToolRuntime` 执行工具，参数校验、超时、权限和日志不变 |
| `await_confirmation` | 写入草案完成后调用 LangGraph `interrupt`，暂停图 |
| `apply_confirmation` | 恢复后按批准/取消处理；批准时才调用 NestJS 创建申请 |
| `finalize` | 补齐最终文字，保证没有工具调用时也有可读输出 |

## 状态字段

状态定义在 `apps/ai/app/agent/state.py`，只保存可序列化的业务数据：

| 字段 | 用途 |
| --- | --- |
| `run_id` | 单次运行标识，同时作为工具调用日志的 `trace_id` |
| `user_id` | 当前登录用户标识，用于审计；不保存 Authorization |
| `query` | 最后一条用户问题，供确定性演示规则判断意图 |
| `input_messages` | 前端传入的 `role/content` 历史，路由层先裁剪窗口并生成摘要 |
| `hits` | 知识库检索片段 |
| `chat_messages` | 发给 OpenAI 兼容接口的消息与工具结果 |
| `tool_calls_used` | 跨检查点累计的本轮工具次数 |
| `step_count` | 本轮已走图节点步数，兜住模型与工具来回空转 |
| `tool_calls_seen` | 已执行工具调用的指纹，用于识别重复调用 |
| `model_calls` | 本轮模型调用次数，受 `AI_AGENT_MAX_MODEL_CALLS` 限制 |
| `stop_reason` | 本轮停止原因，随 `done` 事件回传 |
| `pending_tool_calls` | 模型已要求、尚未执行的工具调用 |
| `pending_confirmation` | 待确认草案的安全摘要，不含一次性 token |
| `confirmation_decision` | `approved` / `cancelled` |
| `confirmation_result` | 确认创建后的申请摘要 |
| `final_text` / `answer_streamed` | 最终文本与是否已经流式输出 |

## 历史窗口与摘要

`/chat` 在进入图之前执行两层压缩：先按 `AI_CHAT_MAX_MESSAGES` 与 `AI_CHAT_MAX_CHARS` 保留最近消息窗口，
再把被移出的较早轮次压缩成摘要。摘要按会话保存在 `ai.sessions.meta.history`，用消息前缀指纹判断缓存是否仍有效；
历史未变化时不重复调用模型。摘要失败或超时（`AI_CHAT_SUMMARY_TIMEOUT_SECONDS`）会退回确定性截取摘要，不阻塞本轮问答。
窗口和摘要只影响送入模型的消息，`ai.messages` 仍保存完整历史；n8n 后端自带记忆窗口，只做消息裁剪不额外调用摘要模型。

`GraphRuntime` 只存在于本次调用的 `config["configurable"]` 中，包含 `httpx.AsyncClient`、工具运行时、当前用户凭据和 `PendingWrite`，不会被检查点序列化。

## 检查点

使用官方 `langgraph-checkpoint-postgres` 的 `AsyncPostgresSaver`，服务启动时执行 `setup()`。专用连接池通过 `options=-c search_path=ai` 把框架表放进 `ai` schema：

| 表 | 说明 |
| --- | --- |
| `ai.checkpoints` | 每个 super-step 的状态快照 |
| `ai.checkpoint_blobs` | 状态通道的序列化数据 |
| `ai.checkpoint_writes` | 节点写入记录 |
| `ai.checkpoint_migrations` | LangGraph 框架迁移版本 |

线程 ID 由前端会话标识和用户标识组成，例如 `user:<user_id>:<client_thread_id>`。前端首次请求不传 `thread_id`，服务端生成并通过 SSE `thread` 事件返回；后续轮次回传同一个值，确认接口用 `ai.confirmations.thread_id` 找到暂停中的图。匿名会话每次请求使用独立命名空间，且没有业务工具权限。

检查点只保存 `user_id`、`run_id`、对话和业务工具结果。原始 `Authorization` 不进入检查点；每次 `/confirm` 恢复前重新读取 NestJS 会话并复检 `purchase_request:create` 权限。

## 人工确认与恢复

1. 模型调用 `create_purchase_request_draft`，工具只做物料/供应商校验并生成预览，返回 `pending_confirmation` 和一次性 token。
2. `tools` 节点把 token 放进 `tool_result` SSE，图在 `await_confirmation` 节点 `interrupt`，本轮 SSE 正常结束并发送 `[DONE]`。
3. 用户点击“确认创建”调用 `POST /api/ai/confirm`：服务端原子消费 token，核对 token 归属和当前角色，然后用 `Command(resume={"decision":"approved"})` 恢复图。
4. `apply_confirmation` 节点使用已消费凭证中的业务载荷调用 NestJS `POST /purchase-requests`，写入 `ai.tool_traces` 的 `confirmed` 记录，再把结果返回给确认接口。
5. 用户点击“取消”调用 `POST /api/ai/cancel`：同样消费 token，以 `cancelled` 恢复图，不调用业务创建接口。

异常处理：

- token 不存在、已消费或超过 `AI_CONFIRM_TTL_SECONDS`：返回 `confirmation_expired`，需要重新生成草案。
- token 属于其他账号：返回 `confirmation_forbidden`，不会消费或恢复。
- 重复确认：第二次消费得到 `expired`，不会再次写入。
- 恢复超时或图状态缺失：返回明确错误；旧版本没有 `thread_id` 的凭证仍走原有直接创建路径。
- 取消请求失败不会让用户继续持有已消费 token；检查点中的旧中断不会再执行。

## SSE 兼容

路径 `POST /api/ai/chat` 不变，原有事件全部保留：

| 事件 | 说明 |
| --- | --- |
| `token` | 文字增量或可读提示 |
| `tool_call` / `tool_result` | 工具过程与确认卡片数据 |
| `sources` | 知识库引用 |
| `warning` | 知识库或会话校验降级 |
| `error` | 稳定错误码 |
| `done` | 本轮停止原因、工具次数、模型次数与步数 |
| `data: [DONE]` | 本轮结束 |

新增事件不会破坏旧前端：

| 事件 | 说明 |
| --- | --- |
| `thread` | 返回前端会话标识，后续请求可回传 `thread_id` |
| `node` | 节点 `start/end` 进度，前端未知事件自动忽略 |

`apps/web/src/api/ai.ts` 已识别 `thread`，并在组件内保存后回传；旧逻辑不认识该事件时仍会正常显示文字、工具卡片和确认按钮。

## 护栏

- 单轮最多 5 次工具调用；达到上限后提示补充信息并结束。
- 单轮最多 8 次模型调用、12 个图节点步数；同一工具同一参数重复出现时立即停止，`done.stop_reason` 返回 `duplicate_tool_call`、`model_limit` 或 `step_limit`。
- 每次图调用有 30 秒墙钟上限；人工等待确认的时间不计入恢复后的 30 秒。
- 单个工具默认 8 秒超时，参数经 Pydantic 校验，HTTP 4xx/5xx、超时和未预期异常都转为结构化中文错误。
- 工具白名单、角色权限矩阵和执行层二次校验保持不变；不新增任意 SQL、任意 URL 或直连业务表的工具。
- 写入仍只走 `POST /purchase-requests`，确认前不落库；调用日志继续写 `ai.tool_traces`，并记录 `result_ref`、`source_scope` 与 `observed_at`。
- 确认写入带幂等键；超时、5xx 或网络中断返回 `write_unknown`，提示到业务列表核对，不能当作失败盲目重试。

## 未完成项与限制

- 真实模型链路尚未在本次改动中重新做完整回归；单元测试和评估使用 mock，避免依赖外网。
- 检查点行当前不会自动按天数清理；生产环境需要补保留策略和备份。
- 多工具并行、长期语义记忆和团队级确认共享仍未实现；跨轮会话历史与白名单回答偏好已实现。
- 数据库不可用时服务会退回进程内 `MemorySaver` 并标记健康检查 `degraded`，此时重启不能恢复中断。
- `n8n` 工作流仍复用原 Agent 接口，不额外复制业务工具或权限规则。
