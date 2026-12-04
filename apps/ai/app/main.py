"""FastAPI 启动入口：缺少模型密钥或数据库时仍可提供健康检查。"""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db.connection import create_pool
from app.routers.api import router
from app.services.confirmations import ConfirmationStore


@asynccontextmanager
async def lifespan(application: FastAPI):
    """集中关闭网络与数据库连接，取消流式请求时不会遗留连接。"""
    # 应用状态只持有依赖对象，不保存跨用户聊天历史。
    application.state.settings = get_settings()
    application.state.pool = create_pool()
    # 写入类工具的确认凭证默认保存在单进程内存，重启后自动失效。
    application.state.confirmations = ConfirmationStore(
        application.state.settings.confirm_ttl_seconds
    )
    async with application.state.pool:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10)) as client:
            application.state.http = client
            yield


# 模块级实例供 uvicorn 导入，初始化建表由独立命令显式执行。
app = FastAPI(title="采购协同 AI", version=get_settings().version, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in get_settings().cors_origins.split(",")],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)
app.include_router(router)
