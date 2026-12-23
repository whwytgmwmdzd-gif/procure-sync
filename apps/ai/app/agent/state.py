"""LangGraph 状态与运行时上下文。"""

from dataclasses import dataclass, field
from typing import Any, TypedDict

import httpx
from psycopg_pool import AsyncConnectionPool

from app.config import Settings
from app.services.confirmations import ConfirmationStore, PendingWrite
from app.services.handoffs import HandoffStore
from app.services.memories import MemoryStore
from app.services.tool_audit import ToolAuditStore
from app.services.tool_receipts import ToolReceiptStore
from app.skills.models import SkillTemplate
from app.tools.handlers import ToolContext
from app.tools.runtime import ToolRuntime


class AgentState(TypedDict, total=False):
    """可在 Postgres 检查点中恢复的 Agent 状态。"""

    # 单次运行的稳定标识，也是工具调用日志的 trace_id。
    run_id: str
    # 当前登录用户标识；Authorization 不进入状态。
    user_id: str
    # 最近一条用户问题，用于无 Key 演示模式判断意图。
    query: str
    # 前端传入的历史消息，仅保留 role/content。
    input_messages: list[dict[str, Any]]
    # 知识库检索片段，准备节点会把它注入 system 消息。
    hits: list[dict[str, Any]]
    # 发给 OpenAI 兼容接口的消息列表，包含工具结果。
    chat_messages: list[dict[str, Any]]
    # 本轮已经执行的工具次数，跨检查点累计。
    tool_calls_used: int
    # 本轮已经走过的图节点步数，用于兜住模型与工具来回空转。
    step_count: int
    # 已执行工具调用的指纹，用于识别模型重复调用同一工具同一参数。
    tool_calls_seen: list[str]
    # 已调用模型的次数，用于节点事件和调试。
    model_calls: int
    # 无 Key 演示模式的阶段计数。
    mock_stage: int
    # 最近一次模型响应的 token 用量，写入首个工具日志。
    pending_usage: int | None
    # 当前模型响应要求执行但尚未执行的工具调用。
    pending_tool_calls: list[dict[str, Any]]
    # 等待人工确认的安全摘要，不包含一次性 token。
    pending_confirmation: dict[str, Any] | None
    # 人工确认结果：approved / cancelled / expired。
    confirmation_decision: str | None
    # 确认创建后的业务申请。
    confirmation_result: dict[str, Any] | None
    # 确认状态：confirmed / cancelled / failed。
    confirmation_status: str | None
    # 确认失败时的结构化错误。
    confirmation_error: dict[str, Any] | None
    # 尚未流式输出的最终文本；已流式输出时为空。
    final_text: str
    # 当前节点是否已经把最终文本写成 token 事件。
    answer_streamed: bool
    # 达到工具调用上限时结束本轮。
    limit_reached: bool
    # 模型致命错误已发送 error 帧，finalize 不再补发文本。
    fatal_error: bool
    # 最近一次工具结果，演示模式据此决定下一步。
    last_tool: dict[str, Any] | None
    # 图正常收尾标记，避免同一检查点在调试时重复判断结束状态。
    finished: bool
    # 本轮停止原因，随 done 事件回传，便于前端解释为什么结束。
    stop_reason: str
    # 本轮注入的长期记忆；只保留必要字段，原文已在提示词中做长度限制。
    memories: list[dict[str, Any]]
    # 是否实际注入长期记忆，用于 SSE 调试事件和观测 span。
    memory_used: bool
    # 用户明确要求或 Agent 判断需要转人工。
    handoff_requested: bool
    # 转人工稳定原因编码与给人工客服的摘要。
    handoff_reason: str
    handoff_summary: str
    # 转人工记录 ID 与状态；检查点存在期间用于恢复。
    handoff_id: str
    handoff_status: str
    # 人工回复正文与处理人显示名。
    handoff_reply: str
    handoff_assigned_name: str


@dataclass
class GraphRuntime:
    """一次图调用所需的运行时依赖，不写入检查点。"""

    # 当前服务配置，节点读取超时、模型和工具上限。
    settings: Settings
    # 共享 HTTP 客户端，模型与业务接口都复用它。
    http: httpx.AsyncClient | None
    # 业务接口客户端，测试可替换为固定夹具。
    business: Any
    # 工具注册表与执行器，保留参数校验、权限和日志逻辑。
    tool_runtime: ToolRuntime
    # 当前请求的用户身份、权限和 Authorization。
    tool_context: ToolContext
    # 一次性确认凭证仓库，供写入工具签发和确认恢复使用。
    confirmations: ConfirmationStore
    # AI schema 连接池，工具日志与检查点操作共用数据库配置。
    pool: AsyncConnectionPool | None
    # 本轮图调用的墙钟截止时间，节点和工具执行都会检查。
    deadline: float
    # 当前 LangGraph 检查点线程标识。
    thread_id: str
    # 仅 /confirm 恢复图时存在，包含已消费 token 对应的写入载荷。
    pending_write: PendingWrite | None = None
    # 单次运行观测采集器；只存在本次调用内存，不写入检查点。
    observer: Any = None
    # 写操作确认回执仓库，确认与恢复两阶段共写同一条记录。
    receipts: ToolReceiptStore | None = None
    # 全量工具审计仓库，记录工具调用与确认门禁事件。
    audits: ToolAuditStore | None = None
    # 长期记忆仓储，供记忆工具写入；流式检索由路由层预取后放入 extras。
    memories: MemoryStore | None = None
    # 与知识库同源同维度的向量提供方，供记忆工具和检索复用。
    memory_provider: Any = None
    # 用户长期记忆开关，关闭时工具拒绝自动写入。
    memory_enabled: bool = True
    # 转人工记录仓储，图节点创建和关闭记录时使用。
    handoffs: HandoffStore | None = None
    # 供测试或扩展节点读取的附加信息，不参与序列化。
    extras: dict[str, Any] = field(default_factory=dict)
    # 本次请求选中的技能模板；只存在运行时内存，不写入检查点。
    skill: SkillTemplate | None = None
