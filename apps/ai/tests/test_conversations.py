"""验证会话接口按登录用户隔离，并确认聊天回复在结束帧前完成持久化。"""

from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import app
from app.services.business_api import BusinessAPI


class FakeConversationStore:
    """记录会话仓储调用，避免单元测试依赖真实 PostgreSQL。"""

    def __init__(self):
        """初始化固定会话和写入记录。"""
        self.conversation_id = str(uuid4())
        self.appended: list[tuple[str, str, str, str, dict]] = []

    async def list_for_user(self, user_id: str, limit: int):
        """只返回属于测试登录账号的一条摘要。"""
        assert user_id == "user-1"
        assert limit == 30
        return [
            {
                "id": self.conversation_id,
                "title": "查询库存预警",
                "created_at": "2026-12-16T08:00:00+00:00",
                "updated_at": "2026-12-16T08:01:00+00:00",
                "message_count": 2,
            }
        ]

    async def get_for_user(self, user_id: str, conversation_id: str):
        """返回固定详情并验证路由传递的归属与 UUID。"""
        assert user_id == "user-1"
        assert conversation_id == self.conversation_id
        return {
            "id": self.conversation_id,
            "title": "查询库存预警",
            "created_at": "2026-12-16T08:00:00+00:00",
            "updated_at": "2026-12-16T08:01:00+00:00",
            "messages": [
                {
                    "id": str(uuid4()),
                    "role": "user",
                    "content": "查询库存预警",
                    "meta": {"kind": "chat"},
                    "created_at": "2026-12-16T08:00:00+00:00",
                }
            ],
        }

    async def delete_for_user(self, user_id: str, conversation_id: str) -> bool:
        """验证删除操作同样使用当前登录账号。"""
        assert user_id == "user-1"
        return conversation_id == self.conversation_id

    async def ensure(self, user_id: str, requested_id: str | None, first_message: str):
        """为新聊天返回固定 UUID，并保留用户首条问题。"""
        assert user_id == "user-1"
        assert first_message == "你好"
        return {"id": self.conversation_id, "title": first_message}

    async def append_message(
        self,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
        meta: dict,
    ) -> bool:
        """记录用户和助手消息，供断言确认顺序与来源元数据。"""
        self.appended.append((user_id, conversation_id, role, content, meta))
        return True


def _mock_session(monkeypatch):
    """把 NestJS 会话校验替换为固定登录用户。"""

    async def fake_session(_self, authorization: str):
        assert authorization == "Bearer test-token"
        return {"id": "user-1", "role": "admin"}

    monkeypatch.setattr(BusinessAPI, "session", fake_session)


def test_conversation_api_requires_login_and_uses_current_user(monkeypatch):
    """列表、详情和删除接口都只能通过当前 Bearer 会话访问。"""
    _mock_session(monkeypatch)
    store = FakeConversationStore()
    with TestClient(app) as client:
        app.state.conversations = store
        assert client.get("/api/ai/conversations").status_code == 401

        headers = {"Authorization": "Bearer test-token"}
        listed = client.get("/api/ai/conversations", headers=headers)
        assert listed.status_code == 200
        assert listed.json()["items"][0]["title"] == "查询库存预警"

        detail = client.get(
            f"/api/ai/conversations/{store.conversation_id}",
            headers=headers,
        )
        assert detail.status_code == 200
        assert detail.json()["messages"][0]["content"] == "查询库存预警"

        deleted = client.delete(
            f"/api/ai/conversations/{store.conversation_id}",
            headers=headers,
        )
        assert deleted.status_code == 204


def test_chat_persists_user_and_assistant_before_done(monkeypatch):
    """同一稳定会话先保存用户问题，再在 DONE 前保存完整助手回复。"""
    _mock_session(monkeypatch)

    async def fake_stream_agent(*_args, **_kwargs):
        """用两个增量事件模拟模型流式输出。"""
        yield "token", {"content": "你好，"}
        yield "token", {"content": "我是采购助手。"}

    monkeypatch.setattr("app.routers.api.stream_agent", fake_stream_agent)
    store = FakeConversationStore()
    with TestClient(app) as client:
        app.state.settings = Settings(llm_api_key=SecretStr("test-key"))
        app.state.conversations = store
        response = client.post(
            "/api/ai/chat",
            headers={"Authorization": "Bearer test-token"},
            json={"messages": [{"role": "user", "content": "你好"}], "use_knowledge_base": False},
        )

    assert response.status_code == 200
    assert store.conversation_id in response.text
    assert response.text.rstrip().endswith("data: [DONE]")
    assert [(item[2], item[3]) for item in store.appended] == [
        ("user", "你好"),
        ("assistant", "你好，我是采购助手。"),
    ]
    assert store.appended[-1][4]["kind"] == "chat"


class _HistoryStore(FakeConversationStore):
    """放宽首条消息断言，并提供摘要缓存，专门验证历史窗口链路。"""

    async def ensure(self, user_id: str, requested_id: str | None, first_message: str):
        """允许任意最新问题，避免固定断言限制窗口测试。"""
        return {"id": self.conversation_id, "title": first_message}

    async def history_memory(self, user_id: str, conversation_id: str) -> dict:
        """初始没有已压缩摘要。"""
        return {}

    async def save_history_memory(
        self,
        user_id: str,
        conversation_id: str,
        summary: str,
        covered: int,
        prefix_hash: str,
    ) -> None:
        """记录摘要，便于断言缓存写回。"""
        self.saved_summary = summary


def test_chat_passes_window_and_summary_to_agent(monkeypatch):
    """长历史只把最近窗口和摘要交给 Agent，原始最新问题仍原样落库。"""
    _mock_session(monkeypatch)
    captured: dict = {}

    class FakeAdapter:
        """返回固定摘要的假模型适配器。"""

        async def complete_chat(self, settings, http, messages, deadline) -> str:
            """不访问真实模型。"""
            return "较早轮次摘要"

    monkeypatch.setattr("app.services.history.get_adapter", lambda provider: FakeAdapter())

    async def fake_stream_agent(*args, **kwargs):
        """记录路由传入的消息窗口与摘要。"""
        captured["messages"] = args[4]
        captured["summary"] = kwargs.get("history_summary")
        yield "token", {"content": "好的"}

    monkeypatch.setattr("app.routers.api.stream_agent", fake_stream_agent)
    store = _HistoryStore()
    history = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"第{index}条"}
        for index in range(12)
    ]
    with TestClient(app) as client:
        app.state.settings = Settings(
            llm_api_key=SecretStr("test-key"),
            chat_max_messages=4,
            chat_max_chars=60000,
        )
        app.state.conversations = store
        response = client.post(
            "/api/ai/chat",
            headers={"Authorization": "Bearer test-token"},
            json={"messages": history, "use_knowledge_base": False},
        )

    assert response.status_code == 200
    assert len(captured["messages"]) == 4
    assert captured["summary"] == "较早轮次摘要"
    assert store.appended[0][3] == "第10条"


def test_chat_falls_back_to_window_when_summary_fails(monkeypatch):
    """摘要链路异常时仍按窗口继续，不能中断本轮 SSE。"""
    _mock_session(monkeypatch)

    async def broken_summary(*_args, **_kwargs):
        """模拟摘要压缩抛出未预期异常。"""
        raise RuntimeError("summary down")

    monkeypatch.setattr("app.routers.api.build_history_plan", broken_summary)
    captured: dict = {}

    async def fake_stream_agent(*args, **kwargs):
        """记录降级后仍进入 Agent 的窗口。"""
        captured["messages"] = args[4]
        yield "token", {"content": "好的"}

    monkeypatch.setattr("app.routers.api.stream_agent", fake_stream_agent)
    store = _HistoryStore()
    history = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"第{index}条"}
        for index in range(12)
    ]
    with TestClient(app) as client:
        app.state.settings = Settings(
            llm_api_key=SecretStr("test-key"),
            chat_max_messages=4,
            chat_max_chars=60000,
        )
        app.state.conversations = store
        response = client.post(
            "/api/ai/chat",
            headers={"Authorization": "Bearer test-token"},
            json={"messages": history, "use_knowledge_base": False},
        )

    assert response.status_code == 200
    assert len(captured["messages"]) == 4
    assert response.text.rstrip().endswith("data: [DONE]")
