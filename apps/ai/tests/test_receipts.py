"""覆盖工具回执：来源接口、观测时间与本轮序号。"""

import asyncio

from pydantic import SecretStr

from app.config import Settings
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.business_api import BusinessError
from app.services.confirmations import ConfirmationStore


class FakeBusiness:
    """返回固定库存数据，工具回执应带出真实来源接口。"""

    async def get(self, path: str, authorization: str, params: dict | None = None):
        """只有库存接口有数据，其余路径返回不存在。"""
        if path.startswith("/inventory/summary"):
            return {
                "items": [
                    {
                        "materialId": "m-1",
                        "name": "抗磨液压油",
                        "unit": "桶",
                        "balance": 12,
                        "pendingInbound": 0,
                        "safetyStock": 20,
                        "belowSafety": True,
                        "shortage": 8,
                        "suggestedPurchase": 8,
                    }
                ]
            }
        raise BusinessError("not_found", "没有数据", 404)

    async def post(self, path: str, authorization: str, payload: dict):
        """测试不触发写入。"""
        raise BusinessError("not_found", "没有数据", 404)


def test_tool_result_carries_receipt():
    """工具结果附带来源接口、观测时间与序号，回答可据此标注出处。"""

    async def exercise():
        """无模型密钥时走确定性分支，收集工具结果事件。"""
        # 显式清空密钥，确保测试走确定性分支而不受本地 .env 影响。
        settings = Settings(agent_timeout_seconds=5, llm_api_key=SecretStr(""))
        events = []
        async for item in stream_agent(
            settings,
            None,  # type: ignore[arg-type]
            None,  # type: ignore[arg-type]
            ConfirmationStore(300),
            [ChatMessage(role="user", content="抗磨液压油库存还剩多少")],
            [],
            "Bearer " + "a" * 64,
            user={"id": "user-1", "role": "admin"},
            business=FakeBusiness(),
        ):
            events.append(item)
        return events

    events = asyncio.run(exercise())
    result = next(payload for name, payload in events if name == "tool_result")
    receipt = result["receipt"]
    assert receipt["source_scope"] == "GET /inventory/summary"
    assert receipt["kind"] == "business"
    assert receipt["index"] == 1
    assert receipt["result_ref"]
    assert receipt["observed_at"]
    assert receipt["status"] == "ok"
