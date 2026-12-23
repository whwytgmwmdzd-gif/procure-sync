"""FastAPI 启动入口：缺少模型密钥或数据库时仍可提供健康检查。"""

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.a2a.bus import A2AEventBus
from app.a2a.router import router as a2a_router
from app.a2a.router import well_known_router
from app.a2a.store import A2ATaskStore
from app.config import get_settings
from app.db.connection import create_checkpoint_pool, create_pool
from app.mcp.sessions import McpSessionStore
from app.routers.api import router
from app.routers.mcp import router as mcp_router
from app.services.confirmations import ConfirmationStore
from app.services.conversations import ConversationStore
from app.services.tool_audit import ToolAuditStore, configure_audit_store
from app.services.tool_receipts import ToolReceiptStore, configure_receipt_store
from app.skills import get_skill_registry
from app.tools.settings import ToolSettingsStore, configure_tool_settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    """集中关闭网络与数据库连接，取消流式请求时不会遗留连接。"""
    # 应用状态只持有依赖对象，不保存跨用户聊天历史。
    application.state.settings = get_settings()
    # Skill 模板在启动阶段严格校验，非法字段或未知工具直接阻止服务带病启动。
    get_skill_registry(application.state.settings.skills_dir or None)
    application.state.pool = create_pool()
    # 检查点连接池使用独立 search_path，避免 LangGraph 表落到 public。
    application.state.checkpoint_pool = create_checkpoint_pool()
    application.state.checkpointer = MemorySaver()
    # 确认凭证写入 ai.confirmations，多实例共享且重启后仍能按 TTL 校验。
    application.state.confirmations = ConfirmationStore(
        application.state.settings.confirm_ttl_seconds,
        application.state.pool,
    )
    # MCP 会话只保存在进程内，重启后客户端重新 initialize 即可。
    application.state.mcp_sessions = McpSessionStore(
        ttl_seconds=application.state.settings.mcp_session_ttl_seconds,
        max_sessions=application.state.settings.mcp_max_sessions,
    )
    # 会话与消息持久化到 ai schema，前端刷新后可恢复并按登录账号隔离。
    application.state.conversations = ConversationStore(application.state.pool)
    # 写操作确认回执与工具开关共享数据库，进程内缓存供图运行时读取。
    application.state.receipt_store = ToolReceiptStore(application.state.pool)
    application.state.audit_store = ToolAuditStore(application.state.pool)
    application.state.tool_settings = ToolSettingsStore(application.state.pool)
    # A2A 任务跨请求可查，事件总线只负责当前进程内的 SSE 订阅。
    application.state.a2a_store = A2ATaskStore(application.state.pool)
    application.state.a2a_bus = A2AEventBus()
    configure_receipt_store(application.state.receipt_store)
    configure_audit_store(application.state.audit_store)
    configure_tool_settings(application.state.tool_settings)
    pool_opened = False
    try:
        # 数据库离线时仍允许服务启动，健康检查会明确报告 degraded。
        await application.state.pool.open(wait=True)
        pool_opened = True
        # 初始化命令通常先建好 ai schema；这里兜底本地先启动服务的场景。
        async with application.state.pool.connection() as connection:
            await connection.execute("CREATE SCHEMA IF NOT EXISTS ai")
        await application.state.checkpoint_pool.open()
        # 建表初始化完成后读取管理员工具开关，缺表时保持默认全部启用。
        await application.state.tool_settings.load()
        saver = AsyncPostgresSaver(application.state.checkpoint_pool)
        await saver.setup()
        application.state.checkpointer = saver
    except Exception:
        # 数据库或检查点不可用时保留内存检查点，健康检查会标记 degraded。
        logger.warning("AI 数据库或 LangGraph 检查点初始化失败", exc_info=True)
        application.state.checkpointer = MemorySaver()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10)) as client:
            application.state.http = client
            yield
    finally:
        if pool_opened:
            await application.state.pool.close()
        try:
            await application.state.checkpoint_pool.close()
        except Exception:
            logger.debug("关闭检查点连接池时已处于关闭状态", exc_info=True)


# 模块级实例供 uvicorn 导入，初始化建表由独立命令显式执行。
app = FastAPI(title="采购协同 AI", version=get_settings().version, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in get_settings().cors_origins.split(",")],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    # MCP 客户端需要回传会话与协议版本头，浏览器预检必须显式放行并暴露响应头。
    allow_headers=[
        "Content-Type",
        "Authorization",
        "Mcp-Session-Id",
        "MCP-Protocol-Version",
    ],
    expose_headers=["Mcp-Session-Id", "MCP-Protocol-Version"],
)
app.include_router(router)
app.include_router(mcp_router)
app.include_router(a2a_router)
app.include_router(well_known_router)
