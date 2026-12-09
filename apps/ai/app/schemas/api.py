"""使用 Pydantic 限制输入规模并公开 OpenAPI 字段说明。"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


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


class SearchRequest(BaseModel):
    """调试检索限制返回数量，避免一次读出整个知识库。"""

    query: str = Field(min_length=1, max_length=5000, description="检索文本")
    top_k: int = Field(default=5, ge=1, le=50, description="最多返回的片段数")


class SearchHit(BaseModel):
    """分值为余弦相似度，哈希模式仅用于联调。"""

    document_id: UUID = Field(description="所属文档")
    filename: str = Field(description="来源文件名")
    chunk_index: int = Field(description="从零开始的片段序号")
    content: str = Field(description="片段原文")
    similarity: float = Field(description="余弦相似度")
    meta: dict = Field(description="切片元数据")


class SearchResponse(BaseModel):
    """返回提供方标识，明确开发哈希向量与真实语义向量的差别。"""

    embedding_provider: str = Field(description="当前检索向量提供方")
    hits: list[SearchHit] = Field(description="按相似度降序排列的结果")
