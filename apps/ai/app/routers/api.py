"""AI 研发接口，不自动执行工具或读取业务数据。"""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from app.schemas.api import (
    ChatRequest,
    DocumentResponse,
    HealthResponse,
    SearchRequest,
    SearchResponse,
)
from app.services.documents import extract_text, save_document, search_documents, split_text
from app.services.embedding import create_embedding
from app.services.rag import build_messages, retrieve_sources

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


def sse_payload(payload: dict) -> str:
    """把结构化事件编码为统一的 SSE data 帧。"""
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


def sse_error(code: str, message: str) -> str:
    """错误使用与正常 chunk 相同的 data 帧，前端无需解析堆栈。"""
    return sse_payload({"error": {"code": code, "message": message}})


@router.post("/chat")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    """先检索知识库，再按 OpenAI SSE 格式转发增量并附引用来源。"""
    settings = request.app.state.settings

    async def stream() -> AsyncIterator[str]:
        """错误保持 SSE 协议可读，绝不把上游鉴权响应或密钥直接返回。"""
        if not settings.llm_configured:
            yield sse_error("llm_not_configured", "未配置 AI_LLM_API_KEY，请配置模型后重试。")
            yield "data: [DONE]\n\n"
            return
        query = next(
            (message.content for message in reversed(body.messages) if message.role == "user"),
            "",
        )
        hits: list[dict] = []
        if body.use_knowledge_base and query:
            try:
                provider = create_embedding(settings, request.app.state.http)
                hits, sources = await retrieve_sources(
                    request.app.state.pool,
                    provider,
                    query,
                    settings.kb_top_k,
                    settings.kb_min_similarity,
                )
                if sources:
                    yield sse_payload({"type": "sources", "sources": sources})
            except (ValueError, KeyError, TypeError, httpx.HTTPError, DatabaseError, PoolTimeout):
                yield sse_payload(
                    {"type": "warning", "message": "知识库检索失败，本轮仅使用通用对话。"}
                )
        try:
            async with request.app.state.http.stream(
                "POST",
                f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key.get_secret_value()}"},
                json={
                    "model": settings.llm_model,
                    "stream": True,
                    "messages": build_messages(body.messages, hits),
                },
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if await request.is_disconnected():
                        return
                    if line.startswith("data:"):
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            yield "data: [DONE]\n\n"
                            return
                        event = json.loads(payload)
                        if "error" in event:
                            raise ValueError("上游模型返回错误")
                        yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        except (httpx.HTTPError, ValueError):
            yield sse_error("llm_unavailable", "模型服务调用失败，请检查模型配置、网络或额度。")
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
