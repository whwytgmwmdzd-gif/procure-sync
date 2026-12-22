"""查询改写的 JSON 解析、去重、多轮历史与失败回退。"""

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.query_rewrite import (
    parse_rewrite_payload,
    rewrite_query,
)


class FakeAdapter:
    """记录送入模型的 messages，并按固定内容或异常返回。"""

    def __init__(
        self,
        content: str | None = None,
        error: Exception | None = None,
        delay: float = 0,
    ):
        """保存响应内容、异常与模拟延迟。"""
        self.content = content
        self.error = error
        self.delay = delay
        self.messages: list[dict] = []

    async def complete_chat(self, settings, http, messages, deadline):
        """模拟非流式模型调用，不访问网络。"""
        self.messages = messages
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.content or ""


def _settings(**overrides) -> Settings:
    """构造开启改写且带测试密钥的配置。"""
    values = {
        "llm_api_key": SecretStr("test-key"),
        "query_rewrite_enabled": True,
        "query_rewrite_timeout_seconds": 1,
    }
    values.update(overrides)
    return Settings(**values)


def test_parse_rewrite_payload_dedupes_and_limits():
    """重复检索式被去重，最多保留配置的 3 条。"""
    payload = json.dumps(
        {
            "resolved_query": "评标委员会专家比例是多少",
            "queries": [
                "评标委员会专家比例",
                "评标委员会专家比例",
                "评标委员会 专家 人数",
                "技术经济专家 三分之二",
                "不应保留的第四条",
            ],
        },
        ensure_ascii=False,
    )
    result = parse_rewrite_payload(payload, "那个专家比例呢", 3)
    assert result.used_llm is True
    assert result.resolved == "评标委员会专家比例是多少"
    assert len(result.queries) == 3
    assert len(set(result.queries)) == 3


def test_parse_rewrite_payload_accepts_fenced_json():
    """模型输出带代码围栏和前后解释时仍能解析。"""
    payload = '说明：\n```json\n{"resolved_query": "履约保证金上限", "queries": []}\n```'
    result = parse_rewrite_payload(payload, "保证金最高多少", 3)
    assert result.queries == ["履约保证金上限"]


def test_parse_rewrite_payload_ignores_trailing_data():
    """模型连续输出两个 JSON 对象时只取首个完整对象。"""
    payload = (
        '{"resolved_query": "合同变更审批", "queries": ["合同变更 10%"]}'
        '{"resolved_query": "多余对象", "queries": []}'
    )
    result = parse_rewrite_payload(payload, "变更超过10%", 3)
    assert result.resolved == "合同变更审批"
    assert result.queries == ["合同变更审批", "合同变更 10%"]


def test_parse_rewrite_payload_rejects_invalid_json():
    """没有 JSON 对象时抛出 ValueError，由上层回退原始问题。"""
    with pytest.raises(ValueError):
        parse_rewrite_payload("我不知道怎么改写", "原问题", 3)


def test_rewrite_uses_history_and_strips_current_message():
    """多轮历史进入提示词，末尾重复的当前问题不会被当成历史。"""
    content = json.dumps(
        {"resolved_query": "单一来源采购需要几名专家论证", "queries": ["单一来源 专家论证"]},
        ensure_ascii=False,
    )
    adapter = FakeAdapter(content)
    history = [
        ChatMessage(role="user", content="我们准备单一来源采购一台设备"),
        ChatMessage(role="assistant", content="需要先做唯一性论证。"),
        ChatMessage(role="user", content="那它需要几名专家论证"),
    ]
    result = asyncio.run(
        rewrite_query(
            "那它需要几名专家论证",
            history,
            _settings(),
            httpx.AsyncClient(),
            adapter=adapter,
        )
    )
    assert result.resolved == "单一来源采购需要几名专家论证"
    assert result.queries == ["单一来源采购需要几名专家论证", "单一来源 专家论证"]
    assert adapter.messages[0]["role"] == "system"
    assert [row["role"] for row in adapter.messages[1:]] == ["user", "assistant", "user"]
    assert adapter.messages[-1]["content"].endswith("那它需要几名专家论证")


def test_rewrite_falls_back_on_timeout():
    """模型超时后回退原始问题，且保留失败原因供日志排查。"""
    adapter = FakeAdapter("{}", delay=0.2)
    result = asyncio.run(
        rewrite_query(
            "合同变更超过10%怎么办",
            [],
            _settings(query_rewrite_timeout_seconds=0.01),
            httpx.AsyncClient(),
            adapter=adapter,
        )
    )
    assert result.used_llm is False
    assert result.queries == ["合同变更超过10%怎么办"]
    assert "TimeoutError" in result.error


def test_rewrite_skips_model_when_not_configured():
    """未配置密钥时直接回退，不发起模型调用。"""
    adapter = FakeAdapter("不应被调用")
    result = asyncio.run(
        rewrite_query(
            "供应商准入评分",
            [],
            _settings(llm_api_key=SecretStr("")),
            httpx.AsyncClient(),
            adapter=adapter,
        )
    )
    assert result.error == "llm_not_configured"
    assert adapter.messages == []
