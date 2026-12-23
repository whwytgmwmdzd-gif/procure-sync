"""按 A2A 0.3.0 生成采购助手的公开 Agent Card。"""

from typing import Any

from app.a2a.protocol import A2A_PROTOCOL_VERSION


def build_agent_card(base_url: str, version: str) -> dict[str, Any]:
    """由真实服务配置生成 Agent Card，地址不写死，便于反向代理和多环境部署。"""
    root = base_url.rstrip("/")
    endpoint = f"{root}/api/ai/a2a"
    return {
        "protocolVersion": A2A_PROTOCOL_VERSION,
        "name": "采购协同采购助手",
        "description": (
            "采购协同平台的采购业务助手，可回答采购制度、查询库存与采购申请状态、"
            "查询供应商和审批待办。所有业务调用都按调用方的登录账号与部门权限执行。"
        ),
        "url": endpoint,
        "preferredTransport": "JSONRPC",
        "additionalInterfaces": [{"url": endpoint, "transport": "JSONRPC"}],
        "version": version,
        "capabilities": {
            "streaming": True,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "securitySchemes": {
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": "采购协同 NestJS 登录接口签发的 Bearer 令牌",
            }
        },
        "security": [{"bearerAuth": []}],
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [
            {
                "id": "procurement-policy-qa",
                "name": "采购制度问答",
                "description": (
                    "基于已发布且当前账号可见的采购知识库，回答申请、询价、报价、"
                    "订单、入库、发票、付款与审批制度问题。"
                ),
                "tags": ["采购制度", "流程问答", "知识库"],
                "examples": [
                    "采购申请被驳回后如何修改并重新提交？",
                    "订单入库需要哪些前置条件？",
                ],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain"],
            },
            {
                "id": "purchase-request-status",
                "name": "采购申请状态查询",
                "description": (
                    "按采购申请单号查询当前阶段、明细、审批记录与金额；"
                    "数据范围由调用方账号的角色和部门决定。"
                ),
                "tags": ["采购申请", "状态查询", "审批"],
                "examples": ["查询采购申请 PR-20261204103000-123 的状态"],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain", "application/json"],
            },
            {
                "id": "inventory-status",
                "name": "库存与安全库存查询",
                "description": (
                    "查询物料结存、待入库、安全库存、缺口与建议采购量，"
                    "结果按当前账号所属部门过滤。"
                ),
                "tags": ["库存", "安全库存", "采购建议"],
                "examples": ["抗磨液压油库存还剩多少？", "哪些物料低于安全库存？"],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain", "application/json"],
            },
        ],
    }
