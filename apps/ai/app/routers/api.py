"""AI 接口：知识库检索、Agent 工具对话、写操作确认与调用日志。"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from app.schemas.api import (
    ChatRequest,
    ConfirmRequest,
    DocumentResponse,
    HealthResponse,
    SearchRequest,
    SearchResponse,
)
from app.services.agent import stream_agent
from app.services.business_api import BusinessAPI, BusinessError
from app.services.documents import extract_text, save_document, search_documents, split_text
from app.services.embedding import create_embedding
from app.services.rag import retrieve_sources
from app.services.traces import recent_traces, record_trace
from app.tools.handlers import failure

# 所有 AI 接口统一位于独立前缀，便于网关单独路由。
router = APIRouter(prefix="/api/ai")


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> dict:
    """依赖不可用时仍返回 200，让调用方区分存活和就绪状态。"""
    settings = request.app.state.settings
    db_ok = False
    try:
        async with request.app.state.pool.connection() as connection:
            await connection.execute("SELECT 1 FROM ai.documents LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.chunks LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.sessions LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.messages LIMIT 0")
            await connection.execute("SELECT 1 FROM ai.tool_traces LIMIT 0")
            cursor = await connection.execute("""
                SELECT format_type(atttypid, atttypmod) AS type FROM pg_attribute
                WHERE attrelid = 'ai.chunks'::regclass AND attname = 'embedding'
            """)
            row = await cursor.fetchone()
            db_ok = row is not None and row["type"] == f"vector({settings.embedding_dim})"
    except (DatabaseError, PoolTimeout):
        pass
    return {
        "status": "ok" if db_ok else "degraded",
        "db_ok": db_ok,
        "llm_configured": settings.llm_configured,
        "version": settings.version,
    }


def sse_event(name: str, payload: dict) -> str:
    """把具名事件编码为 SSE 帧，前端按 event 字段分流。"""
    return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def sse_error(code: str, message: str) -> str:
    """错误使用具名事件，前端无需解析堆栈。"""
    return sse_event("error", {"code": code, "message": message})


@router.post("/chat")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    """先检索知识库，再交给 Agent 循环调用工具并流式返回。"""
    settings = request.app.state.settings
    authorization = request.headers.get("authorization", "")

    async def stream() -> AsyncIterator[str]:
        """错误保持 SSE 协议可读，绝不把上游鉴权响应或密钥直接返回。"""
        deadline = time.monotonic() + settings.agent_timeout_seconds
        timeout_message = (
            f"本轮处理已达到 {settings.agent_timeout_seconds:g} 秒上限，"
            "请补充信息后重试。"
        )
        query = next(
            (message.content for message in reversed(body.messages) if message.role == "user"),
            "",
        )
        hits: list[dict] = []
        if body.use_knowledge_base and query:
            try:
                provider = create_embedding(settings, request.app.state.http)
                hits, sources = await asyncio.wait_for(
                    retrieve_sources(
                        request.app.state.pool,
                        provider,
                        query,
                        settings.kb_top_k,
                        settings.kb_min_similarity,
                    ),
                    timeout=max(0.001, deadline - time.monotonic()),
                )
                if sources:
                    yield sse_event("sources", {"sources": sources})
            except (ValueError, KeyError, TypeError, httpx.HTTPError, DatabaseError, PoolTimeout):
                yield sse_event("warning", {"message": "知识库检索失败，本轮仅使用通用对话。"})
            except TimeoutError:
                yield sse_event("token", {"content": timeout_message})
                yield "data: [DONE]\n\n"
                return
        try:
            async with asyncio.timeout(max(0.001, deadline - time.monotonic())):
                async for name, payload in stream_agent(
                    settings,
                    request.app.state.http,
                    request.app.state.pool,
                    request.app.state.confirmations,
                    body.messages,
                    hits,
                    authorization,
                    deadline=deadline,
                ):
                    if await request.is_disconnected():
                        return
                    yield sse_event(name, payload)
        except TimeoutError:
            yield sse_event("token", {"content": timeout_message})
        except Exception:
            # 未预期异常只返回稳定错误码，详细堆栈留在服务端日志。
            yield sse_error("agent_failed", "AI 助手处理失败，请稍后重试。")
        finally:
            yield "data: [DONE]\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/confirm")
async def confirm(body: ConfirmRequest, request: Request) -> dict:
    """用户确认后才真正调用业务接口创建采购申请。"""
    settings = request.app.state.settings
    if not body.confirmed:
        return failure("confirmation_required", "请先在确认卡片上确认创建。")
    authorization = request.headers.get("authorization", "")
    token_status, pending = await request.app.state.confirmations.consume(
        body.token, authorization
    )
    if token_status == "forbidden":
        return failure("confirmation_forbidden", "确认凭证与当前登录账号不匹配，请重新生成草案。")
    if token_status == "expired" or pending is None:
        return failure("confirmation_expired", "确认凭证不存在、已使用或已过期，请重新生成草案。")

    started = time.perf_counter()
    business = BusinessAPI(request.app.state.http, settings.api_base_url)
    try:
        created = await business.post("/purchase-requests", authorization, pending.payload)
    except BusinessError as error:
        await record_trace(
            request.app.state.pool,
            trace_id=pending.trace_id,
            tool_name=pending.tool_name,
            arguments=pending.preview,
            status="confirm_failed",
            duration_ms=int((time.perf_counter() - started) * 1000),
            error={"code": error.code, "message": error.message},
        )
        return failure(error.code, error.message)
    except Exception:
        await record_trace(
            request.app.state.pool,
            trace_id=pending.trace_id,
            tool_name=pending.tool_name,
            arguments=pending.preview,
            status="confirm_failed",
            duration_ms=int((time.perf_counter() - started) * 1000),
            error={"code": "internal_error", "message": "确认创建失败"},
        )
        return failure("internal_error", "确认创建失败，请稍后重试。")

    await record_trace(
        request.app.state.pool,
        trace_id=pending.trace_id,
        tool_name=pending.tool_name,
        arguments=pending.preview,
        status="confirmed",
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    return {"ok": True, "data": {"request": created}, "error": None}


@router.get("/traces")
async def tool_traces(
    request: Request, limit: int = Query(default=20, ge=1, le=100)
) -> dict:
    """返回最近工具调用记录，供开发联调与评估排查。"""
    business = BusinessAPI(request.app.state.http, request.app.state.settings.api_base_url)
    try:
        user = await business.get("/auth/session", request.headers.get("authorization", ""))
    except BusinessError as error:
        raise HTTPException(error.status_code or 502, error.message) from error
    if user.get("role") != "admin":
        raise HTTPException(403, "仅管理员可查询工具调用日志")
    try:
        return {"items": await recent_traces(request.app.state.pool, limit)}
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error


@router.post("/documents", response_model=DocumentResponse, status_code=201)
async def upload_document(
    request: Request,
    file: UploadFile = File(description="UTF-8 文本或含文字层的 PDF"),
    chunk_size: int | None = Form(default=None, ge=50, le=10000),
    overlap: int | None = Form(default=None, ge=0, le=9999),
) -> dict:
    """限制上传体积与片段数量，解析失败不创建数据库记录。"""
    settings = request.app.state.settings
    size = chunk_size if chunk_size is not None else settings.chunk_size
    shared = overlap if overlap is not None else settings.chunk_overlap
    try:
        if shared >= size:
            raise ValueError("overlap 必须小于 chunk_size")
        data = await file.read(settings.max_upload_bytes + 1)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(413, "上传文件超出大小限制")
        filename = Path((file.filename or "document.txt").replace("\\", "/")).name
        text = await run_in_threadpool(extract_text, filename, data)
        # 先计算窗口上限，防止极大重叠在生成列表时耗尽内存。
        if len(text) > size + 1999 * (size - shared):
            raise HTTPException(413, "片段数超过 2000，请拆分文件或增大 chunk_size")
        chunks = split_text(text, size, shared)
        if len(chunks) > 2000:
            raise HTTPException(413, "片段数超过 2000，请拆分文件或增大 chunk_size")
        provider = create_embedding(settings, request.app.state.http)
        return await save_document(
            request.app.state.pool,
            provider,
            filename,
            file.content_type or "application/octet-stream",
            chunks,
            size,
            shared,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error
    finally:
        await file.close()


@router.post("/search", response_model=SearchResponse)
async def search(body: SearchRequest, request: Request) -> dict:
    """显式调试检索接口，暂不将片段自动注入模型上下文。"""
    if not body.query.strip():
        raise HTTPException(422, "query 不能为空白")
    try:
        provider = create_embedding(request.app.state.settings, request.app.state.http)
        return await search_documents(request.app.state.pool, provider, body.query, body.top_k)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except (httpx.HTTPError, KeyError, TypeError) as error:
        raise HTTPException(502, "Embedding 服务响应异常，请检查配置与维度") from error
    except (DatabaseError, PoolTimeout) as error:
        raise HTTPException(503, "AI 数据库不可用，请检查连接并执行初始化脚本") from error
