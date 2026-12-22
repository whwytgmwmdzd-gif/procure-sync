"""覆盖无密钥启动、流式失败、向量一致性和文档边界。"""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import app
from app.schemas.api import ChatMessage
from app.services.business_api import BusinessAPI
from app.services.documents import extract_text, split_text
from app.services.embedding import HashEmbedding, OpenAIEmbedding, create_embedding
from app.services.rag import build_messages


def test_chunking_preserves_text_boundaries():
    """窗口既覆盖末尾，也不会产生仅重复上一块尾部的冗余切片。"""
    assert split_text("abcdefghij", 6, 2) == ["abcdef", "efghij"]
    assert split_text("短文", 50, 10) == ["短文"]
    with pytest.raises(ValueError):
        split_text("abc", 2, 2)


def test_document_validation():
    """中文 UTF-8 可读取，空文件、非法格式和坏 PDF 返回可读错误。"""
    assert extract_text("采购.md", "采购申请".encode()) == "采购申请"
    for name, data in [("empty.txt", b" "), ("file.exe", b"x"), ("bad.pdf", b"invalid")]:
        with pytest.raises(ValueError):
            extract_text(name, data)


def test_hash_embedding_is_deterministic_and_normalized():
    """开发提供方在不同实例中产生同一向量，维度和余弦距离可直接入库。"""
    first = asyncio.run(HashEmbedding(1024).embed(["采购申请", "采购申请"]))
    second = asyncio.run(HashEmbedding(1024).embed(["采购申请"]))
    assert first[0] == first[1] == second[0]
    assert len(first[0]) == 1024
    assert sum(value * value for value in first[0]) == pytest.approx(1)


def test_embedding_configuration_is_not_silently_downgraded():
    """远程配置残缺时拒绝写入哈希向量，避免污染已有向量空间。"""
    with pytest.raises(ValueError):
        create_embedding(
            Settings(
                embedding_base_url="",
                embedding_api_key=SecretStr(""),
                embedding_model="configured",
            ),
            httpx.AsyncClient(),
        )


def test_remote_embedding_rejects_wrong_dimensions():
    """真实接口维度错误时在入库前失败。"""

    async def exercise():
        """通过模拟 HTTP 响应验证外部接口契约，无需模型密钥。"""
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1]}]})
            )
        ) as client:
            provider = OpenAIEmbedding(
                Settings(embedding_base_url="https://example.test/v1"), client
            )
            with pytest.raises(ValueError, match="维度"):
                await provider.embed(["test"])

    asyncio.run(exercise())


def test_chat_without_key_is_readable_sse():
    """没有真实 Key 时切换到确定性演示 Agent，仍返回可读的 SSE。"""
    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr(""))
        response = client.post(
            "/api/ai/chat", json={"messages": [{"role": "user", "content": "你好"}]}
        )
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        assert "event: warning" in response.text
        assert "演示 Agent" in response.text
        assert "event: token" in response.text
        assert "data: [DONE]" in response.text
        assert client.post("/api/ai/chat", json={"messages": []}).status_code == 422


def test_chat_forwards_multiturn_and_streams_chunks():
    """验证多轮消息原样发给上游，中文增量与 DONE 帧可被浏览器读取。"""

    def upstream(request: httpx.Request) -> httpx.Response:
        """模拟两个增量和结束事件，避免把完整响应误当成流式输出。"""
        assert b'"stream":true' in request.content
        assert b'"role":"assistant"' in request.content
        return httpx.Response(
            200,
            text=(
                'data: {"choices":[{"delta":{"content":"你好"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"，采购助手"}}]}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr("test-key"))
        original = app.state.http
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        response = client.post(
            "/api/ai/chat",
            json={
                "messages": [
                    {"role": "user", "content": "你好"},
                    {"role": "assistant", "content": "你好"},
                    {"role": "user", "content": "继续"},
                ],
                "use_knowledge_base": False,
            },
        )
        asyncio.run(app.state.http.aclose())
        app.state.http = original
        assert response.status_code == 200
        assert "采购助手" in response.text
        # 新增 thread/node 事件后帧数不再固定为 3，按事件类型统计文字增量。
        assert response.text.count("event: token") == 2
        assert response.text.count("data: [DONE]") == 1


def test_chat_hides_upstream_auth_errors():
    """上游错误体可能含敏感信息，调用方只收到稳定错误码。"""
    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr("test-key"))
        original = app.state.http
        app.state.http = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(401, text="sensitive upstream detail")
            )
        )
        response = client.post(
            "/api/ai/chat",
            json={
                "messages": [{"role": "user", "content": "test"}],
                "use_knowledge_base": False,
            },
        )
        asyncio.run(app.state.http.aclose())
        app.state.http = original
        assert "llm_unavailable" in response.text
        assert "sensitive" not in response.text


def test_rag_prompt_numbers_sources_and_keeps_history():
    """片段进入 system 消息并编号，用户和助手历史保持原顺序。"""
    messages = [
        ChatMessage(role="user", content="驳回后怎么处理"),
        ChatMessage(role="assistant", content="请说明问题"),
        ChatMessage(role="user", content="采购申请"),
    ]
    hits = [
        {
            "filename": "01-采购申请与审批.md",
            "chunk_index": 0,
            "content": "被驳回的申请由原申请人修改并重新提交。",
            "similarity": 0.71,
        }
    ]
    result = build_messages(messages, hits)
    assert result[0]["role"] == "system"
    assert "[K1] 来源：01-采购申请与审批.md" in result[0]["content"]
    assert "[K1]" in result[0]["content"]
    assert [row["role"] for row in result[1:]] == ["user", "assistant", "user"]


def test_chat_emits_sources_and_injects_context(monkeypatch):
    """聊天先发送来源事件，再把同一片段编号后交给上游模型。"""
    captured = {}

    async def fake_search(pool, provider, query, top_k, access=None):
        """避免单元测试依赖真实数据库和向量服务。"""
        return {
            "embedding_provider": provider.identity,
            "hits": [
                {
                    "document_id": "00000000-0000-0000-0000-000000000001",
                    "filename": "01-采购申请与审批.md",
                    "chunk_index": 0,
                    "content": "采购申请被驳回后由原申请人修改并重新提交。",
                    "meta": {},
                    "similarity": 0.72,
                }
            ],
        }

    def upstream(request: httpx.Request) -> httpx.Response:
        """记录上游请求体，确认 system 消息携带知识库片段。"""
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            text=(
                'data: {"choices":[{"delta":{"content":"根据制度[1]，可以重提。"}}]}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    monkeypatch.setattr("app.services.rag.search_documents", fake_search)
    monkeypatch.setattr(
        "app.routers.api.create_embedding", lambda settings, client: HashEmbedding(8)
    )
    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr("test-key"))
        original = app.state.http
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        response = client.post(
            "/api/ai/chat",
            json={"messages": [{"role": "user", "content": "驳回后怎么办"}]},
        )
        asyncio.run(app.state.http.aclose())
        app.state.http = original
        assert response.status_code == 200
        assert "event: sources" in response.text
        assert '"sources":' in response.text
        assert "01-采购申请与审批.md" in response.text
        assert "根据制度[1]" in response.text
        # 匿名访问不开放业务工具，请求体直接省略 tools，兼容不接受空数组的网关。
        assert "tools" not in captured["body"]
        assert captured["body"]["messages"][0]["role"] == "system"
    assert "[K1] 来源：01-采购申请与审批.md" in captured["body"]["messages"][0]["content"]


def test_prisma_schema_parameter_is_removed():
    """兼容现有 Prisma URL，同时保留 sslmode 等连接参数。"""
    settings = Settings(
        AI_DATABASE_URL="postgresql://user:pass@localhost/db?schema=public&sslmode=require"
    )
    assert settings.database_dsn == "postgresql://user:pass@localhost/db?sslmode=require"


def test_upload_rejects_excessive_overlap_before_allocating_chunks(monkeypatch):
    """高重叠的大文本在切片分配和模型调用前被拒绝。"""

    async def fake_session(self, authorization):
        """提供知识库管理员会话，验证鉴权之后的参数校验顺序。"""
        return {
            "id": "admin-user",
            "displayName": "系统管理员",
            "role": "admin",
            "permissions": ["knowledge:manage"],
        }

    monkeypatch.setattr(BusinessAPI, "session", fake_session)
    with TestClient(app) as client:
        response = client.post(
            "/api/ai/documents",
            files={"file": ("large.txt", b"a" * 3000, "text/plain")},
            data={"chunk_size": "50", "overlap": "49"},
            headers={"Authorization": "Bearer test"},
        )
        assert response.status_code == 413
