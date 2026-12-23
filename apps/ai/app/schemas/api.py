"""使用 Pydantic 限制输入规模并公开 OpenAPI 字段说明。"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatMessage(BaseModel):
    """客户端保留的多轮对话消息，工具结果不会由客户端回传。"""

    role: Literal["system", "user", "assistant"] = Field(description="消息角色")
    content: str = Field(min_length=1, max_length=30000, description="消息文本")


class ChatRequest(BaseModel):
    """本轮包含客户端保留的历史消息，可按需检索内部知识库。"""

    messages: list[ChatMessage] = Field(min_length=1, max_length=100, description="多轮上下文")
    use_knowledge_base: bool = Field(
        default=True, description="是否检索采购知识库并注入引用片段"
    )
    thread_id: str | None = Field(
        default=None,
        max_length=64,
        pattern=r"^[A-Za-z0-9._:-]+$",
        description="前端会话标识；不传时由服务端生成并在 thread 事件返回",
    )
    skill_id: str | None = Field(
        default=None,
        max_length=64,
        description="可选 Skill 模板 id；不传或为空时保持默认通用助手行为",
    )

    @field_validator("skill_id")
    @classmethod
    def normalize_skill_id(cls, value: str | None) -> str | None:
        """去掉首尾空白并把空字符串归一为未选择技能。"""
        text = (value or "").strip()
        return text or None


class ConversationSummary(BaseModel):
    """会话列表项只包含恢复列表所需的信息。"""

    id: UUID = Field(description="当前登录账号拥有的会话 UUID")
    title: str = Field(description="由首条用户问题生成的会话标题")
    created_at: datetime = Field(description="会话创建时间")
    updated_at: datetime = Field(description="最近一条消息写入时间")
    message_count: int = Field(description="会话中的消息数量")


class ConversationListResponse(BaseModel):
    """历史会话列表按最近更新时间倒序返回。"""

    items: list[ConversationSummary] = Field(description="当前用户可见的会话列表")


class StoredConversationMessage(BaseModel):
    """持久化消息保留角色、正文和引用等展示元数据。"""

    id: UUID = Field(description="消息 UUID")
    role: Literal["system", "user", "assistant", "tool"] = Field(description="消息角色")
    content: str = Field(description="消息正文")
    meta: dict[str, Any] = Field(description="来源、告警和业务展示元数据")
    created_at: datetime = Field(description="消息写入时间")


class ConversationDetail(BaseModel):
    """会话详情最多返回最近 100 条消息，供前端恢复完整对话视图。"""

    id: UUID = Field(description="当前登录账号拥有的会话 UUID")
    title: str = Field(description="会话标题")
    created_at: datetime = Field(description="会话创建时间")
    updated_at: datetime = Field(description="会话最近更新时间")
    messages: list[StoredConversationMessage] = Field(description="按时间正序排列的消息")


class PreferenceUpdate(BaseModel):
    """用户显式设置的回答偏好；只接受白名单字段，不保存业务事实。"""

    model_config = ConfigDict(extra="forbid")

    response_style: Literal["concise", "detailed", ""] | None = Field(
        default=None,
        description="回答风格；concise 简洁，detailed 详细，传空字符串可清除",
    )
    use_markdown: bool | None = Field(
        default=None,
        description="是否优先使用 Markdown 表格和列表；null 表示不修改",
    )


class MemoryCreate(BaseModel):
    """用户手动新增一条长期记忆。"""

    kind: Literal["preference", "supplier_fact", "profile", "topic"] = Field(
        description="记忆类型：偏好、供应商事实、画像或常问主题"
    )
    content: str = Field(
        min_length=2,
        max_length=500,
        description="要记住的简洁事实，不允许密钥或个人敏感信息",
    )


class MemoryUpdate(BaseModel):
    """编辑记忆；只传需要变化的字段。"""

    kind: Literal["preference", "supplier_fact", "profile", "topic"] | None = Field(
        default=None,
        description="新的记忆类型，null 表示不修改",
    )
    content: str | None = Field(
        default=None,
        min_length=2,
        max_length=500,
        description="新的记忆正文，变化时会重新生成向量",
    )


class MemorySettingsUpdate(BaseModel):
    """用户级长期记忆开关。"""

    enabled: bool = Field(
        description="false 时停止检索注入与 Agent 自动写入，已有记忆保留"
    )


class HandoffReplyRequest(BaseModel):
    """人工客服提交回复并恢复暂停的图。"""

    reply: str = Field(
        min_length=1,
        max_length=3000,
        description="给用户的最终人工回复，会写入会话历史和转人工记录",
    )


class ApprovalNotificationRequest(BaseModel):
    """n8n 通知工作流提交的待审批单号集合，供 AI 服务做持久化去重。"""

    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(
        default_factory=list,
        max_length=200,
        description="待审批申请 UUID 列表，单次最多 200 条",
    )
    request_nos: dict[str, str] = Field(
        default_factory=dict,
        description="申请 UUID 到业务单号的映射，仅用于排查通知来源",
    )


class ConfirmRequest(BaseModel):
    """写入类工具的一次性确认参数。"""

    token: str = Field(
        min_length=1,
        max_length=200,
        description="create_purchase_request_draft 返回的待确认 token",
    )
    confirmed: bool = Field(
        default=True,
        description="必须为 true，表示用户已在确认卡片上明确同意创建",
    )


class CancelRequest(BaseModel):
    """取消待确认写入时的一次性凭证。"""

    token: str = Field(
        min_length=1,
        max_length=200,
        description="create_purchase_request_draft 返回的待确认 token",
    )


class FeedbackRequest(BaseModel):
    """用户对一条助手消息的反馈；同一消息重复提交时覆盖原评分与原因。"""

    model_config = ConfigDict(extra="forbid")

    message_id: str = Field(
        min_length=1,
        max_length=160,
        description="助手消息标识；新消息由服务端返回，历史消息使用数据库 UUID",
    )
    thread_id: str = Field(
        default="",
        max_length=160,
        description="所属会话线程；可关联到具体运行与历史会话",
    )
    run_id: UUID | None = Field(
        default=None,
        description="助手回答对应的运行 ID；只能关联当前登录用户自己的运行",
    )
    rating: Literal[-1, 1] = Field(
        description="评价方向：1 为点赞，-1 为点踩",
    )
    reasons: list[
        Literal["irrelevant", "wrong_answer", "inaccurate_citation", "incomplete", "other"]
    ] = Field(
        default_factory=list,
        max_length=5,
        description="点踩原因编码：答非所问、答案错误、引用不准、信息不全或其他",
    )
    comment: str = Field(
        default="",
        max_length=1000,
        description="可选文字说明；点赞时可为空",
    )


class BadCaseRequest(BaseModel):
    """管理员把运行标记为 Bad Case 时提交的候选信息。"""

    model_config = ConfigDict(extra="forbid")

    run_id: UUID = Field(description="要标记的 AI 运行 ID")
    target: Literal["agent", "rag"] = Field(
        default="agent",
        description=(
            "候选导出的评测集目标：agent 生成 cases.yaml 风格，"
            "rag 生成 rag_queries.yaml 风格"
        ),
    )
    note: str = Field(
        default="",
        max_length=2000,
        description="管理员排查备注，导出 YAML 时保留在 note 字段",
    )
    reference_answer: str = Field(
        default="",
        max_length=5000,
        description="RAG 候选的参考答案，后续人工核对后再纳入正式评测集",
    )
    expected_tools: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Agent 候选期望工具序列，留空待人工补充",
    )
    expect: dict[str, Any] = Field(
        default_factory=dict,
        description="Agent 候选期望结果，例如 final_contains 或 confirmation",
    )
    category: str = Field(
        default="single_turn",
        max_length=64,
        description="RAG 候选类别，默认 single_turn",
    )
    gold: list[dict[str, Any]] = Field(
        default_factory=list,
        max_length=20,
        description="RAG 候选 gold 文档与短语标注，留空待人工补充",
    )


class SupplierDraftItem(BaseModel):
    """多轮供应商收集中的一家供应商；只提交本轮新增或修改的字段。"""

    index: int = Field(
        ge=1,
        le=20,
        description="供应商在本次批量创建中的序号，从 1 开始",
    )
    code: str | None = Field(default=None, max_length=64, description="供应商编码")
    name: str | None = Field(default=None, max_length=200, description="供应商名称")
    contact_name: str | None = Field(default=None, max_length=100, description="联系人")
    contact_phone: str | None = Field(default=None, max_length=50, description="联系电话")
    email: str | None = Field(default=None, max_length=200, description="邮箱")
    address: str | None = Field(default=None, max_length=500, description="地址")
    status: Literal["enabled", "disabled"] | None = Field(
        default=None,
        description="启用状态；未填写时写入 enabled",
    )


class SupplierDraftUpsertRequest(BaseModel):
    """n8n 每轮提交供应商字段补全结果，服务端负责合并和计算缺失项。"""

    session_id: str = Field(
        min_length=1,
        max_length=160,
        description="按用户隔离的 n8n 会话键",
    )
    requested_count: int = Field(
        ge=1,
        le=20,
        description="用户希望创建的供应商总数",
    )
    suppliers: list[SupplierDraftItem] = Field(
        default_factory=list,
        max_length=20,
        description="本轮新增或修改的供应商字段，不需要重复提交已经完整的供应商",
    )


class SupplierDraftConfirmRequest(BaseModel):
    """用户在聊天中明确确认后，由 n8n 工具提交当前轮原始消息。"""

    session_id: str = Field(
        min_length=1,
        max_length=160,
        description="按用户隔离的 n8n 会话键",
    )
    confirmation_text: str = Field(
        min_length=1,
        max_length=2000,
        description="用户当前轮原始消息，服务端据此校验是否明确确认创建",
    )


class SupplierDraftCancelRequest(BaseModel):
    """用户放弃当前供应商批量创建时，结束对应会话的活动草稿。"""

    session_id: str = Field(
        min_length=1,
        max_length=160,
        description="按用户隔离的 n8n 会话键",
    )


class WriteDraftUpsertRequest(BaseModel):
    """n8n 通用写草稿工具提交的本轮字段增量和操作类型。"""

    operation: str = Field(
        min_length=1,
        max_length=64,
        description="注册表中的写操作标识，例如 material_batch_create",
    )
    session_id: str = Field(
        min_length=1,
        max_length=160,
        description="按用户隔离的 n8n 会话键",
    )
    requested_count: int = Field(
        ge=1,
        le=20,
        description="用户希望创建的条目总数",
    )
    items: list[dict[str, Any]] = Field(
        default_factory=list,
        max_length=20,
        description="本轮项目字段，项目必须带 index；字段由 operation 规范校验",
    )


class WriteDraftActionRequest(BaseModel):
    """通用写操作的确认或取消请求。"""

    operation: str = Field(
        min_length=1,
        max_length=64,
        description="注册表中的写操作标识",
    )
    session_id: str = Field(
        min_length=1,
        max_length=160,
        description="按用户隔离的 n8n 会话键",
    )
    confirmation_text: str | None = Field(
        default=None,
        max_length=2000,
        description="确认时为用户当前轮原始消息；取消时可以留空",
    )


class WriteDraftActiveActionRequest(BaseModel):
    """按当前活动草稿执行的确认或取消请求，操作类型由服务端解析。"""

    session_id: str = Field(
        min_length=1,
        max_length=160,
        description="按用户隔离的 n8n 会话键",
    )
    confirmation_text: str | None = Field(
        default=None,
        max_length=2000,
        description="确认时为用户当前轮原始消息；取消时可以留空",
    )


class ToolToggleRequest(BaseModel):
    """管理员启停指定 AI 工具。"""

    enabled: bool = Field(description="true 启用，false 停用；停用后运行时拒绝调用")


class ReceiptResolveRequest(BaseModel):
    """对结果未知的写操作回执做人工处置并留痕。"""

    resolution: Literal["succeeded", "failed"] = Field(
        description="人工核对后选择成功或失败",
    )
    note: str = Field(
        default="",
        max_length=500,
        description="核对依据或处置说明，写入回执审计",
    )


class HealthResponse(BaseModel):
    """服务存活与外部依赖状态分别报告。"""

    status: Literal["ok", "degraded"] = Field(description="数据库不可用时为 degraded")
    llm_configured: bool = Field(description="是否填写模型连接与密钥")
    db_ok: bool = Field(description="能否读取全部 AI 表且向量维度与配置一致")
    checkpoint_ok: bool = Field(description="LangGraph Postgres 检查点表是否可用")
    version: str = Field(description="服务版本")


class DocumentResponse(BaseModel):
    """仅在文档和全部切片事务提交成功后返回。"""

    id: UUID = Field(description="文档标识")
    filename: str = Field(description="原始文件名")
    chunk_count: int = Field(description="成功写入的片段数")
    embedding_provider: str = Field(description="生成向量的提供方标识")


class KnowledgeDocumentCreate(BaseModel):
    """新建知识库文档的 JSON 参数；文件上传走 multipart 兼容入口。"""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=500, description="文档文件名")
    content: str = Field(min_length=1, max_length=10000000, description="UTF-8 文档正文")
    content_type: str = Field(
        default="text/plain",
        max_length=200,
        description="正文媒体类型，上传文件时由服务器按文件类型推导",
    )
    chunk_size: int | None = Field(
        default=None,
        ge=50,
        le=10000,
        description="切块字符数；为空时使用服务默认配置",
    )
    overlap: int | None = Field(
        default=None,
        ge=0,
        le=9999,
        description="相邻切块重叠字符数；为空时使用服务默认配置",
    )
    version: str = Field(default="", max_length=64, description="业务版本标签")
    department: str = Field(default="", max_length=128, description="文档归属部门")
    visibility_scope: Literal["all", "roles", "departments"] = Field(
        default="all",
        description="适用范围：all 全员、roles 按角色、departments 按部门",
    )
    visibility_roles: list[str] = Field(
        default_factory=list,
        description="按角色限制时允许访问的角色编码",
    )
    visibility_departments: list[str] = Field(
        default_factory=list,
        description="按部门限制时允许访问的部门名称",
    )
    effective_from: str | None = Field(
        default=None,
        max_length=64,
        description="生效时间，支持 YYYY-MM-DD 或 ISO 8601",
    )
    expires_at: str | None = Field(
        default=None,
        max_length=64,
        description="失效时间，支持 YYYY-MM-DD 或 ISO 8601",
    )
    meta: dict[str, Any] = Field(
        default_factory=dict,
        description="标题、标签等扩展元数据；保留既有版本与摘要字段",
    )


class KnowledgeDocumentUpdate(BaseModel):
    """编辑知识库文档的 JSON 参数；未提交字段保持原值。"""

    model_config = ConfigDict(extra="forbid")

    filename: str | None = Field(default=None, max_length=500, description="新的文件名")
    content: str | None = Field(
        default=None,
        max_length=10000000,
        description="新的正文；不传时仅修改元数据并生成新版本",
    )
    content_type: str | None = Field(default=None, max_length=200, description="媒体类型")
    chunk_size: int | None = Field(default=None, ge=50, le=10000, description="切块字符数")
    overlap: int | None = Field(default=None, ge=0, le=9999, description="重叠字符数")
    department: str | None = Field(default=None, max_length=128, description="归属部门")
    visibility_scope: Literal["all", "roles", "departments"] | None = Field(
        default=None,
        description="适用范围；不传时保持原值",
    )
    visibility_roles: list[str] | None = Field(
        default=None,
        description="按角色限制时的角色编码列表",
    )
    visibility_departments: list[str] | None = Field(
        default=None,
        description="按部门限制时的部门列表",
    )
    effective_from: str | None = Field(
        default=None,
        max_length=64,
        description="生效时间；显式传空字符串表示清空",
    )
    expires_at: str | None = Field(
        default=None,
        max_length=64,
        description="失效时间；显式传空字符串表示清空",
    )
    meta: dict[str, Any] | None = Field(
        default=None,
        description="需要合并到既有元数据的扩展字段",
    )


class KnowledgeReviewRequest(BaseModel):
    """审核通过或驳回请求；驳回后文档自动回到草稿。"""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"] = Field(description="审核结论")
    comment: str = Field(default="", max_length=1000, description="审核意见")


class KnowledgeRollbackRequest(BaseModel):
    """回滚到既有版本号；服务端会生成新的发布版本。"""

    model_config = ConfigDict(extra="forbid")

    version_no: int = Field(ge=1, description="要恢复的历史版本号")
    reason: str = Field(default="", max_length=500, description="回滚原因")


class KnowledgeReindexRequest(BaseModel):
    """重建索引参数；不传切块参数时沿用当前版本设置。"""

    model_config = ConfigDict(extra="forbid")

    chunk_size: int | None = Field(default=None, ge=50, le=10000, description="新的切块字符数")
    overlap: int | None = Field(default=None, ge=0, le=9999, description="新的重叠字符数")


class SearchRequest(BaseModel):
    """调试检索限制返回数量，避免一次读出整个知识库。"""

    query: str = Field(min_length=1, max_length=5000, description="检索文本")
    top_k: int = Field(default=5, ge=1, le=50, description="最多返回的片段数")


class SearchHit(BaseModel):
    """分值为命中相似度，词法命中为 trigram 分值；score 为融合排名分。"""

    document_id: UUID = Field(description="所属文档")
    filename: str = Field(description="来源文件名")
    chunk_index: int = Field(description="从零开始的片段序号")
    content: str = Field(description="片段原文")
    similarity: float = Field(description="余弦相似度")
    meta: dict = Field(description="切片元数据")
    match: str = Field(default="vector", description="检索通道：vector/lexical/hybrid")
    score: float = Field(default=0.0, description="倒数排名融合分值")


class SearchResponse(BaseModel):
    """返回提供方标识，明确开发哈希向量与真实语义向量的差别。"""

    embedding_provider: str = Field(description="当前检索向量提供方")
    hits: list[SearchHit] = Field(description="按相似度降序排列的结果")
