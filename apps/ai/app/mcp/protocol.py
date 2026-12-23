"""MCP JSON-RPC 2.0 基础协议：版本、错误结构与工具描述生成。"""

from typing import Any

from app.tools.registry import ToolSpec, openai_schema

# 当前实现的 MCP 规范版本；Streamable HTTP 与 Mcp-Session-Id 从 2025-03-26 起稳定。
MCP_PROTOCOL_VERSION = "2025-06-18"
# 兼容声明：这两个版本都使用 Streamable HTTP，旧版 HTTP+SSE 不在本服务支持范围。
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26")

# JSON-RPC 标准错误码，未知方法与非法参数必须与规范保持一致。
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# 服务端自定义错误码位于 -32000 ~ -32099，用于鉴权、会话与确认门禁。
UNAUTHORIZED = -32001
FORBIDDEN = -32002
SESSION_REQUIRED = -32003
MCP_DISABLED = -32004


class JsonRpcError(Exception):
    """协议层可预期的 JSON-RPC 错误，携带 HTTP 状态供路由直接返回。"""

    def __init__(
        self,
        code: int,
        message: str,
        *,
        data: Any = None,
        http_status: int = 200,
    ):
        """保存错误码、中文说明、可选数据与 HTTP 状态。"""
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.http_status = http_status


def error_payload(
    request_id: Any,
    code: int,
    message: str,
    data: Any = None,
) -> dict[str, Any]:
    """生成 JSON-RPC 2.0 错误响应，id 原样回传（解析失败时为 null）。"""
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def result_payload(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    """生成 JSON-RPC 2.0 成功响应。"""
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def tool_descriptor(spec: ToolSpec) -> dict[str, Any]:
    """把注册表工具映射为 MCP tools/list 条目，参数 schema 直接复用 Pydantic 生成结果。"""
    schema = openai_schema(spec)
    parameters = dict(schema["function"]["parameters"])
    properties = dict(parameters.get("properties") or {})
    if spec.confirm_required:
        # 写工具从未加入必填字段，避免 MCP 客户端首次调用就被 schema 阻断。
        properties["confirmation_token"] = {
            "type": "string",
            "description": (
                "MCP 确认扩展：首次调用返回待确认草案与 token；"
                "核对草案后把 token 放在该字段再次调用同一工具才会真正写入。"
            ),
        }
    parameters["properties"] = properties
    return {
        "name": spec.name,
        "description": spec.description,
        "inputSchema": parameters,
        "annotations": {
            # MCP 客户端据此决定是否展示“只读/破坏性”提示，不替代服务端权限校验。
            "readOnlyHint": spec.read_only,
            "destructiveHint": not spec.read_only,
            "idempotentHint": spec.idempotent,
            "openWorldHint": False,
        },
        "_meta": {
            # 非标准展示信息，帮助客户端区分读写与确认要求。
            "procureSync/readWrite": "read" if spec.read_only else "write",
            "procureSync/confirmationRequired": spec.confirm_required,
            "procureSync/dataScope": spec.data_scope,
            "procureSync/display": spec.display or spec.name,
        },
    }
