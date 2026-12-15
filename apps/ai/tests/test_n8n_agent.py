"""覆盖 n8n 后端配置、鉴权透传、响应兼容和稳定错误。"""

import asyncio
import hashlib
import json

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.n8n_agent import stream_n8n_agent


def test_n8n_backend_requires_bridge_configuration():
    """选择 n8n 时缺少 Webhook 或桥接密钥应在启动前失败。"""
    with pytest.raises(ValidationError, match="AI_N8N_WEBHOOK_URL"):
        Settings(agent_backend="n8n", _env_file=None)
    with pytest.raises(ValidationError, match="AI_N8N_BRIDGE_TOKEN"):
        Settings(
            agent_backend="n8n",
            n8n_webhook_url="http://n8n.test/webhook/chat",
            _env_file=None,
        )


def test_n8n_agent_forwards_user_context_and_returns_token():
    """FastAPI 透传当前用户令牌，并把工作流最终文本转换为 token 事件。"""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        """记录请求头和载荷，返回 n8n 最终回答。"""
        captured["authorization"] = request.headers.get("authorization")
        captured["bridge"] = request.headers.get("x-bridge-token")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"output": "库存充足"})

    async def exercise():
        """直接验证适配器，不依赖真实 n8n 与数据库。"""
        settings = Settings(
            agent_backend="n8n",
            n8n_webhook_url="http://n8n.test/webhook/chat",
            n8n_bridge_token=SecretStr("bridge-secret"),
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return [
                item
                async for item in stream_n8n_agent(
                    settings,
                    client,
                    [ChatMessage(role="user", content="查询库存")],
                    "Bearer user-token",
                    {"id": "user-1"},
                    "user:user-1:thread-1",
                )
            ]

    events = asyncio.run(exercise())
    assert captured["authorization"] == "Bearer user-token"
    assert captured["bridge"] == "bridge-secret"
    assert captured["body"] == {
        "chatInput": "查询库存",
        "threadId": hashlib.sha256(b"user:user-1:thread-1").hexdigest()[:32],
        "userId": "user-1",
        "useKnowledgeBase": True,
        "messages": [{"role": "user", "content": "查询库存"}],
    }
    assert events[-2] == ("node", {"name": "n8n_workflow", "phase": "end"})
    assert events[-1] == ("token", {"content": "库存充足"})


def test_n8n_agent_hides_upstream_error_details():
    """n8n 失败时不把上游敏感正文返回给浏览器。"""

    async def exercise():
        """模拟桥接密钥错误。"""
        settings = Settings(
            agent_backend="n8n",
            n8n_webhook_url="http://n8n.test/webhook/chat",
            n8n_bridge_token=SecretStr("bridge-secret"),
        )
        transport = httpx.MockTransport(
            lambda request: httpx.Response(401, text="sensitive upstream detail")
        )
        async with httpx.AsyncClient(transport=transport) as client:
            return [
                item
                async for item in stream_n8n_agent(
                    settings,
                    client,
                    [ChatMessage(role="user", content="查询库存")],
                    "Bearer user-token",
                    {"id": "user-1"},
                    "thread-1",
                )
            ]

    events = asyncio.run(exercise())
    assert events[-1] == (
        "error",
        {
            "code": "n8n_unauthorized",
            "message": "n8n 工作流鉴权失败，请检查桥接密钥。",
        },
    )
    assert "sensitive" not in str(events)


def test_n8n_agent_forwards_knowledge_sources_and_warning():
    """n8n 命中知识库时，FastAPI 应恢复前端已有的 sources 与 warning 事件。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """返回工作流整理后的引用与检索告警。"""
        return httpx.Response(
            200,
            json={
                "output": "驳回后可修改并重新提交[1]。",
                "warning": "部分知识库片段相似度较低。",
                "sources": [
                    {
                        "filename": "01-采购申请与审批.md",
                        "chunk_index": 2,
                        "similarity": 0.81234,
                    }
                ],
            },
        )

    async def exercise():
        """执行适配器并收集 SSE 事件。"""
        settings = Settings(
            agent_backend="n8n",
            n8n_webhook_url="http://n8n.test/webhook/chat",
            n8n_bridge_token=SecretStr("bridge-secret"),
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return [
                item
                async for item in stream_n8n_agent(
                    settings,
                    client,
                    [ChatMessage(role="user", content="驳回后怎么修改？")],
                    "Bearer " + "a" * 64,
                    {"id": "user-1"},
                    "thread-1",
                )
            ]

    events = asyncio.run(exercise())
    assert ("warning", {"message": "部分知识库片段相似度较低。"}) in events
    assert (
        "sources",
        {
            "sources": [
                {
                    "filename": "01-采购申请与审批.md",
                    "chunk_index": 2,
                    "similarity": 0.8123,
                }
            ]
        },
    ) in events
    assert events[-1][0] == "token"
