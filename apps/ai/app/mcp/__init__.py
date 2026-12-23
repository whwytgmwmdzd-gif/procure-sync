"""MCP 协议层：把现有工具注册表暴露为 Streamable HTTP 工具服务。"""

from app.mcp.protocol import (
    MCP_PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    JsonRpcError,
    error_payload,
    result_payload,
    tool_descriptor,
)
from app.mcp.sessions import McpSession, McpSessionStore

__all__ = [
    "MCP_PROTOCOL_VERSION",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "JsonRpcError",
    "McpSession",
    "McpSessionStore",
    "error_payload",
    "result_payload",
    "tool_descriptor",
]
