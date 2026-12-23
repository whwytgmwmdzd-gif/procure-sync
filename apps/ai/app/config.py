"""集中读取环境配置，缺少外部模型密钥不阻止启动。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 源码位于 monorepo 深层，镜像位于 /app；按目录深度兼容两种布局。
_parents = Path(__file__).resolve().parents
# 镜像依赖环境变量注入，没有仓库根目录时读取服务根目录即可。
_root_env = (_parents[3] if len(_parents) > 3 else _parents[1]) / ".env"


class Settings(BaseSettings):
    """AI 配置只允许通过环境或本地未提交的 .env 覆盖。"""

    # 兼容根目录 Compose 环境文件，同时允许服务目录单独覆盖。
    model_config = SettingsConfigDict(
        env_prefix="AI_",
        env_file=(_root_env, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )
    # 模型服务地址包含 OpenAI 兼容的 /v1 前缀。
    llm_base_url: str = "https://api.openai.com/v1"
    # 密钥使用 SecretStr 避免配置对象被日志意外展开。
    llm_api_key: SecretStr = SecretStr("")
    # 默认模型名仅在填写密钥后参与调用。
    llm_model: str = "gpt-4o-mini"
    # 模型适配器类型；当前实现 OpenAI 兼容协议，为本地模型预留扩展点。
    llm_provider: Literal["openai_compat"] = "openai_compat"
    # 对话编排后端；默认保留现有 LangGraph，切换 n8n 时显式配置。
    agent_backend: Literal["python", "n8n"] = "python"
    # n8n Webhook 仅供 FastAPI 内部调用，不直接暴露给浏览器。
    n8n_webhook_url: str = ""
    # FastAPI 与 n8n 共享的内部请求密钥，避免公开 Webhook 被任意调用。
    n8n_bridge_token: SecretStr = SecretStr("")
    # MCP 工具平台总开关；默认关闭，显式开启后才允许外部 MCP 客户端访问。
    mcp_enabled: bool = False
    # MCP 会话空闲有效期；进程内会话超时后客户端需重新 initialize。
    mcp_session_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    # 进程内最多保留的 MCP 会话数，超过后淘汰最久未使用的会话。
    mcp_max_sessions: int = Field(default=256, ge=1, le=4096)
    # MCP 额外允许的浏览器 Origin；为空时沿用 AI_CORS_ORIGINS，非浏览器客户端可不带 Origin。
    mcp_allowed_origins: str = ""
    # A2A 互操作端点总开关；Agent Card 允许匿名读取，任务调用始终要求 Bearer 登录。
    a2a_enabled: bool = True
    # 对外 Agent Card 与 JSON-RPC 端点使用的基础地址；为空时按当前请求的协议和 Host 生成。
    a2a_public_base_url: str = ""
    # message/send 阻塞等待任务终态的上限；超时后返回当前工作状态而不是伪造成完成。
    a2a_task_timeout_seconds: float = Field(default=90, gt=0, le=600)
    # 单条 A2A 消息最多收录的字符数，避免外部客户端绕过前端限制提交超长文本。
    a2a_max_message_chars: int = Field(default=8000, ge=1, le=30000)
    # A2A 任务默认复用知识库检索；关闭后只走工具与通用对话。
    a2a_use_knowledge_base: bool = True
    # 向量配置任一项填写后必须补齐，避免意外混用本地与远程向量。
    embedding_base_url: str = ""
    # 远程向量接口凭据不会输出到健康检查。
    embedding_api_key: SecretStr = SecretStr("")
    # 模型名参与向量空间标识。
    embedding_model: str = ""
    # 可选向量空间别名；不同容器即使访问地址不同，也可显式复用同一份文档向量。
    embedding_identity: str = ""
    # pgvector HNSW 的 vector 类型索引最多支持 2000 维。
    embedding_dim: int = Field(default=1024, ge=1, le=2000)
    # 单轮最多注入的知识库片段数，过多会挤压对话上下文。
    kb_top_k: int = Field(default=3, ge=1, le=10)
    # 低于该余弦相似度的片段不进入提示词，避免无关制度干扰回答。
    kb_min_similarity: float = Field(default=0.45, ge=-1, le=1)
    # 查询改写总开关；默认关闭，保持升级前的单查询混合检索行为。
    query_rewrite_enabled: bool = False
    # 改写调用模型的独立超时，超时或失败时静默回退原始问题。
    query_rewrite_timeout_seconds: float = Field(default=12, gt=0, le=30)
    # 单次改写最多保留的检索式数量（含指代消解后的主问题）。
    query_rewrite_max_queries: int = Field(default=3, ge=1, le=5)
    # 多轮指代消解时送入模型的最近历史消息条数。
    query_rewrite_history_messages: int = Field(default=4, ge=0, le=12)
    # 精排总开关；关闭时完全沿用现有 RRF 顺序。
    rerank_enabled: bool = False
    # 精排提供方：none 关闭，http 调 TEI/SiliconFlow，local 载入本地 ONNX 模型。
    rerank_provider: Literal["none", "http", "local"] = "none"
    # 粗排阶段送入精排的候选片段数，默认前 20 条。
    rerank_candidates: int = Field(default=20, ge=1, le=100)
    # 精排调用超时，超时后回退粗排 RRF 顺序且不影响问答主流程。
    rerank_timeout_seconds: float = Field(default=15, gt=0, le=60)
    # HTTP 精排服务地址，兼容 TEI 根地址与 SiliconFlow /v1 地址。
    rerank_base_url: str = ""
    # HTTP 精排服务密钥，只从环境变量读取，不写入仓库。
    rerank_api_key: SecretStr = SecretStr("")
    # HTTP 精排模型名；本地提供方使用目录名作为标识。
    rerank_model: str = ""
    # 本地 CrossEncoder 的 ONNX 目录，需包含 tokenizer 与模型文件。
    rerank_model_path: str = ""
    # 本地精排批大小与最大输入长度，控制 CPU 内存占用和单次延迟。
    rerank_batch_size: int = Field(default=8, ge=1, le=64)
    rerank_max_length: int = Field(default=512, ge=32, le=1024)
    # 优先使用独立地址，也接受 Prisma 的 DATABASE_URL 并去掉 schema 查询参数。
    database_url: SecretStr = Field(
        default=SecretStr("postgresql://procure:procure@localhost:5432/procure_sync"),
        validation_alias="AI_DATABASE_URL",
    )
    # 每块按字符切分，重叠用于保留段落边缘上下文。
    chunk_size: int = Field(default=800, ge=50, le=10000)
    # 重叠必须严格小于每块大小，保证窗口向前推进。
    chunk_overlap: int = Field(default=120, ge=0)
    # 上传上限约束内存与 PDF 解析开销。
    max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1)
    # CORS 只开放明确列出的前端来源，多个来源使用逗号分隔。
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080,http://127.0.0.1:8080"
    )
    # 未来工具只允许经由此业务 API 读取数据。
    api_base_url: str = "http://localhost:3000/api"
    # 单轮对话最多允许的模型工具调用次数，防止循环失控。
    agent_max_tool_calls: int = Field(default=5, ge=1, le=5)
    # 单轮对话最多允许的模型调用次数，防止反复重试同一问题。
    agent_max_model_calls: int = Field(default=8, ge=1, le=12)
    # 单轮对话最多允许的图节点步数（模型轮次＋工具轮次），兜住来回空转。
    agent_max_steps: int = Field(default=12, ge=2, le=24)
    # 整轮对话的墙钟上限，包含模型与工具耗时。
    agent_timeout_seconds: float = Field(default=30, gt=0, le=30)
    # 单个工具默认超时，业务接口慢时尽快把结构化错误交还模型。
    tool_timeout_seconds: float = Field(default=8, gt=0, le=120)
    # 写入类工具确认 token 的有效期，过期后需要重新生成草案。
    confirm_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    # 达到该金额的采购申请建议转人工复核；0 表示关闭该提示。
    handoff_amount_threshold: float = Field(default=50000, ge=0)
    # 长期记忆总开关；关闭后不检索也不自动写入，已有数据仍可由用户管理。
    memory_enabled: bool = True
    # 每轮最多注入的长期记忆条数，避免记忆段落挤压知识库与对话历史。
    memory_top_k: int = Field(default=3, ge=1, le=8)
    # 长期记忆的余弦相似度门槛，独立于知识库阈值，避免无关偏好干扰回答。
    memory_min_similarity: float = Field(default=0.45, ge=-1, le=1)
    # 注入提示词的长期记忆总字数上限；单条正文上限用于防止记忆库无限膨胀。
    memory_max_chars: int = Field(default=800, ge=100, le=3000)
    memory_max_content_chars: int = Field(default=500, ge=50, le=2000)
    # 单用户最多保留的记忆条数，避免个人记忆无限增长拖慢向量检索。
    memory_max_items: int = Field(default=200, ge=20, le=1000)
    # 转人工摘要上限，仅保存可读摘要，完整上下文仍留在 LangGraph 检查点。
    handoff_summary_max_chars: int = Field(default=1000, ge=100, le=4000)
    # 多轮收集写操作字段的会话有效期，允许用户分多轮补充供应商信息。
    write_draft_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    # n8n 时代的多轮写草稿接口默认下线；仅迁移排障时显式开启，避免与主 Agent 并存两套写路径。
    legacy_write_drafts_enabled: bool = False
    # Skill 模板目录；留空使用仓库内置 apps/ai/app/skills，配置后启动时严格校验该目录。
    skills_dir: str = ""
    # 每轮送入模型的历史窗口：消息条数与正文字符双上限，避免长对话撑爆上下文。
    chat_max_messages: int = Field(default=16, ge=2, le=100)
    chat_max_chars: int = Field(default=12000, ge=1000, le=60000)
    # 移出窗口的较早轮次压缩成摘要；长度与超时都必须有界，摘要失败不阻塞问答。
    chat_summary_max_chars: int = Field(default=600, ge=100, le=2000)
    chat_summary_timeout_seconds: float = Field(default=6, gt=0, le=15)
    # 服务版本与发布包版本对应。
    version: str = "0.1.0"

    @model_validator(mode="after")
    def validate_chunking(self) -> "Settings":
        """拒绝不前进的切分窗口，避免导入时无限循环。"""
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("AI_CHUNK_OVERLAP 必须小于 AI_CHUNK_SIZE")
        return self

    @model_validator(mode="after")
    def validate_n8n_backend(self) -> "Settings":
        """选择 n8n 时必须完整配置地址和桥接密钥，避免启动后静默失败。"""
        if self.agent_backend == "n8n":
            if not self.n8n_webhook_url:
                raise ValueError("AI_AGENT_BACKEND=n8n 时必须配置 AI_N8N_WEBHOOK_URL")
            if not self.n8n_bridge_token.get_secret_value():
                raise ValueError("AI_AGENT_BACKEND=n8n 时必须配置 AI_N8N_BRIDGE_TOKEN")
        return self

    @property
    def llm_configured(self) -> bool:
        """健康检查只公布是否可调用模型，不暴露密钥。"""
        return bool(self.llm_api_key.get_secret_value() and self.llm_model and self.llm_base_url)

    @property
    def database_dsn(self) -> str:
        """移除 Prisma 专属的 schema 参数，所有 SQL 仍显式指定 ai schema。"""
        parts = urlsplit(self.database_url.get_secret_value())
        query = urlencode(
            [(key, value) for key, value in parse_qsl(parts.query) if key != "schema"]
        )
        return urlunsplit(parts._replace(query=query))

    @property
    def mcp_origin_allowlist(self) -> frozenset[str]:
        """返回 MCP 允许的浏览器来源；未单独配置时复用现有 CORS 白名单。"""
        raw = self.mcp_allowed_origins or self.cors_origins
        return frozenset(item.strip() for item in raw.split(",") if item.strip())


@lru_cache
def get_settings() -> Settings:
    """共享配置实例，避免每次请求重复读环境文件。"""
    # 同时支持系统环境和 .env 中的通用数据库地址。
    from os import environ

    from dotenv import dotenv_values

    values = dotenv_values(_root_env)
    values.update(dotenv_values(".env"))
    values.update(environ)
    dsn = values.get("AI_DATABASE_URL") or values.get("DATABASE_URL")
    return Settings(**({"AI_DATABASE_URL": dsn} if dsn else {}))
