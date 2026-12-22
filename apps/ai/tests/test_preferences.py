"""覆盖显式偏好白名单与提示词注入，不依赖数据库。"""

import pytest

from app.schemas.api import ChatMessage
from app.services.preferences import normalize_preferences
from app.services.rag import build_messages


def test_preferences_only_allow_declared_keys_and_values():
    """未知键和非法枚举值直接拒绝，避免长期记忆变成自由文本。"""
    assert normalize_preferences(
        {"response_style": "CONCISE", "use_markdown": True}
    ) == {"response_style": "concise", "use_markdown": "true"}
    assert normalize_preferences({"response_style": ""}) == {"response_style": ""}
    with pytest.raises(ValueError, match="不支持"):
        normalize_preferences({"default_supplier": "华北机电"})
    with pytest.raises(ValueError, match="只能取"):
        normalize_preferences({"response_style": "verbose"})


def test_preferences_are_injected_into_system_prompt():
    """偏好只影响系统提示，不改变用户消息顺序和内容。"""
    messages = [ChatMessage(role="user", content="查询库存")]

    result = build_messages(
        messages,
        [],
        tool_enabled=True,
        preferences={"response_style": "concise", "use_markdown": False},
    )

    system = result[0]["content"]
    assert "回答保持简洁" in system
    assert "简短纯文本段落" in system
    assert result[1] == {"role": "user", "content": "查询库存"}
