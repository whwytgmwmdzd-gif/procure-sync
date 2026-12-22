"""对话历史窗口与滚动摘要的离线测试，不依赖真实模型和数据库。"""

import asyncio
import time

from pydantic import SecretStr

from app.config import Settings
from app.schemas.api import ChatMessage
from app.services import history
from app.services.rag import build_messages


def _dialog(count: int) -> list[ChatMessage]:
    """构造用户与助手交替的多轮对话，便于断言窗口边界。"""
    return [
        ChatMessage(
            role="user" if index % 2 == 0 else "assistant",
            content=f"第{index}条消息",
        )
        for index in range(count)
    ]


class _Store:
    """内存版摘要缓存，模拟会话存储的读写行为。"""

    def __init__(self) -> None:
        """初始化空缓存。"""
        self.saved: dict[str, dict] = {}

    async def history_memory(self, user_id: str, conversation_id: str) -> dict:
        """返回该会话已保存的摘要。"""
        return self.saved.get(conversation_id, {})

    async def save_history_memory(
        self,
        user_id: str,
        conversation_id: str,
        summary: str,
        covered: int,
        prefix_hash: str,
    ) -> None:
        """记录摘要、覆盖数量与前缀指纹。"""
        self.saved[conversation_id] = {
            "summary": summary,
            "covered": covered,
            "prefix_hash": prefix_hash,
        }


class _Adapter:
    """记录摘要调用参数的假模型适配器。"""

    def __init__(self, text: str = "用户此前确认了单号 PR-001") -> None:
        """保存固定返回值并初始化调用记录。"""
        self.text = text
        self.calls: list[list[dict]] = []

    async def complete_chat(self, settings, http, messages, deadline) -> str:
        """返回固定摘要文本。"""
        self.calls.append(messages)
        return self.text


def _settings(**overrides) -> Settings:
    """构造启用窗口与摘要的最小配置。"""
    values = {
        "llm_api_key": SecretStr("test-key"),
        "chat_max_messages": 4,
        "chat_max_chars": 60000,
        "chat_summary_max_chars": 200,
        "chat_summary_timeout_seconds": 1,
    }
    values.update(overrides)
    return Settings(**values)


def test_plan_history_keeps_message_limit_and_starts_with_user():
    """窗口受条数限制，且第一条必须是用户消息。"""
    plan = history.plan_history(_dialog(30), max_messages=6, max_chars=60000)

    assert len(plan.messages) == 6
    assert plan.trimmed == 24
    assert plan.messages[0].role == "user"


def test_plan_history_enforces_char_budget_and_drops_leading_assistant():
    """字符预算生效后，窗口开头的助手消息会被移除。"""
    messages = [
        ChatMessage(
            role="user" if index % 2 == 0 else "assistant",
            content="字" * 1000,
        )
        for index in range(10)
    ]
    plan = history.plan_history(messages, max_messages=10, max_chars=3000)

    assert plan.chars <= 3000
    assert plan.messages[0].role == "user"
    assert len(plan.messages) == 2


def test_extractive_summary_is_bounded():
    """模型不可用时的兜底摘要也必须满足长度上限。"""
    summary = history.extractive_summary(_dialog(6), max_chars=60)

    assert len(summary) <= 60
    assert "用户:" in summary


def test_build_history_plan_reuses_summary_cache(monkeypatch):
    """历史未变化时复用缓存，重复请求不再调用模型。"""
    adapter = _Adapter()
    monkeypatch.setattr(history, "get_adapter", lambda provider: adapter)
    store = _Store()
    settings = _settings()
    messages = _dialog(10)

    first = asyncio.run(
        history.build_history_plan(
            messages, settings, object(), store, "user-1", "conv-1", time.monotonic() + 5
        )
    )
    second = asyncio.run(
        history.build_history_plan(
            messages, settings, object(), store, "user-1", "conv-1", time.monotonic() + 5
        )
    )

    assert first.summary == "用户此前确认了单号 PR-001"
    assert second.summary == first.summary
    assert len(adapter.calls) == 1


def test_build_history_plan_folds_only_new_older_messages(monkeypatch):
    """历史增长时只把新增的较早消息追加进摘要输入。"""
    adapter = _Adapter()
    monkeypatch.setattr(history, "get_adapter", lambda provider: adapter)
    store = _Store()
    settings = _settings()
    messages = _dialog(10)
    asyncio.run(
        history.build_history_plan(
            messages, settings, object(), store, "user-1", "conv-1", time.monotonic() + 5
        )
    )

    asyncio.run(
        history.build_history_plan(
            _dialog(12), settings, object(), store, "user-1", "conv-1", time.monotonic() + 5
        )
    )

    assert len(adapter.calls) == 2
    prompt = adapter.calls[-1][1]["content"]
    assert "已有摘要" in prompt
    assert "新增较早消息" in prompt


def test_build_history_plan_falls_back_when_model_fails(monkeypatch):
    """模型异常时使用确定性摘要，本轮对话仍可继续。"""

    class _Failing:
        async def complete_chat(self, settings, http, messages, deadline) -> str:
            """模拟上游模型失败。"""
            raise RuntimeError("model down")

    monkeypatch.setattr(history, "get_adapter", lambda provider: _Failing())
    store = _Store()
    plan = asyncio.run(
        history.build_history_plan(
            _dialog(10), _settings(), object(), store, "user-1", "conv-1", time.monotonic() + 5
        )
    )

    assert plan.summary
    assert "用户:" in plan.summary
    assert store.saved["conv-1"]["covered"] == plan.trimmed


def test_build_messages_injects_history_summary():
    """摘要只进入 system 提示，历史消息顺序和内容保持不变。"""
    messages = [ChatMessage(role="user", content="现在的问题")]

    result = build_messages(messages, [], history_summary="用户此前确认了单号 PR-001")

    assert "较早对话摘要" in result[0]["content"]
    assert "PR-001" in result[0]["content"]
    assert result[1] == {"role": "user", "content": "现在的问题"}
