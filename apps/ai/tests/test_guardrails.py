"""覆盖幂等键、重复调用护栏、停止原因与错误责任方。"""

import asyncio

from pydantic import SecretStr

from app.agent.nodes import _tool_fingerprint, handoff_reasons, needs_handoff
from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.confirmations import ConfirmationStore
from app.tools.handlers import failure


def test_confirmation_issues_stable_idempotency_key():
    """签发凭证时生成幂等键，消费后仍能取回同一个值。"""

    async def exercise():
        """走完签发与消费，返回两次得到的幂等键。"""
        store = ConfirmationStore(300)
        token, _ = await store.create(
            tool_name="create_purchase_request_draft",
            trace_id="trace-1",
            authorization="Bearer token",
            payload={"items": []},
            preview={"title": "补库"},
        )
        issued = store._items[token].idempotency_key
        status, pending = await store.consume(token, "Bearer token")
        return issued, status, pending.idempotency_key if pending else ""

    issued, status, consumed = asyncio.run(exercise())
    assert status == "ok"
    assert len(issued) == 32
    assert consumed == issued


def test_tool_fingerprint_ignores_argument_order():
    """参数键顺序不同仍视为同一次调用，避免模型换个顺序绕过护栏。"""
    first = _tool_fingerprint("get_inventory", {"material_name": "油", "limit": 1})
    second = _tool_fingerprint("get_inventory", {"limit": 1, "material_name": "油"})
    third = _tool_fingerprint("get_inventory", {"material_name": "电缆", "limit": 1})
    assert first == second
    assert first != third


def test_failure_carries_error_owner():
    """错误返回结构带责任方，前端据此选择下一步动作。"""
    assert failure("invalid_arguments", "缺参数")["error"]["owner"] == "user"
    assert failure("timeout", "超时")["error"]["owner"] == "system"
    assert failure("forbidden_tool", "无权")["error"]["owner"] == "permission"
    assert failure("business_unavailable", "上游不可用")["error"]["owner"] == "upstream"


def test_mock_turn_emits_done_with_stop_reason():
    """一轮普通问答结束时回传 completed，前端可据此收起“处理中”。"""

    async def exercise():
        """无模型密钥时走确定性分支，收集全部事件。"""
        # 显式清空密钥，确保走确定性分支。
        settings = Settings(agent_timeout_seconds=5, llm_api_key=SecretStr(""))
        events = []
        async for item in stream_agent(
            settings,
            None,  # type: ignore[arg-type]
            None,  # type: ignore[arg-type]
            ConfirmationStore(300),
            [ChatMessage(role="user", content="你好")],
            [],
            "",
        ):
            events.append(item)
        return events

    events = asyncio.run(exercise())
    done = next(payload for name, payload in events if name == "done")
    assert done["stop_reason"] == "completed"
    assert done["tool_calls_used"] == 0


def test_needs_handoff_uses_amount_threshold():
    """金额达到阈值才建议转人工；阈值为 0 表示关闭该提示。"""
    assert needs_handoff({"total_amount": 60000}, 50000)
    assert not needs_handoff({"total_amount": 1000}, 50000)
    assert not needs_handoff({"total_amount": 60000}, 0)
    assert not needs_handoff({}, 50000)


def test_handoff_reasons_cover_missing_price_and_abnormal_items():
    """缺价、重复物料、超多明细和异常数量都要转人工，不再只盯金额。"""
    preview = {
        "total_amount": 0,
        "items": [
            {"material_id": "m-1", "quantity": 1200, "unit_price": 0},
            {"material_id": "m-1", "quantity": 1, "unit_price": 0},
            {"material_id": "m-2", "quantity": 1, "unit_price": 0},
            {"material_id": "m-3", "quantity": 1, "unit_price": 0},
            {"material_id": "m-4", "quantity": 1, "unit_price": 0},
            {"material_id": "m-5", "quantity": 1, "unit_price": 0},
        ],
    }

    reasons = handoff_reasons(preview, 0)

    assert "amount_threshold" not in reasons
    assert "price_missing" in reasons
    assert "duplicate_material" in reasons
    assert "many_items" in reasons
    assert "large_quantity" in reasons
