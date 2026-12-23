"""A2A 0.3.0 协议常量、JSON-RPC 错误与对象构造函数。"""

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

# 采用 A2A 0.3.0：方法名与任务状态字符串与现有客户端生态一致。
A2A_PROTOCOL_VERSION = "0.3.0"

# JSON-RPC 方法名按 A2A 0.3.0 规范保持 category/action 形式。
METHOD_SEND = "message/send"
METHOD_STREAM = "message/stream"
METHOD_GET = "tasks/get"
METHOD_CANCEL = "tasks/cancel"
METHOD_RESUBSCRIBE = "tasks/resubscribe"

# 标准 JSON-RPC 错误码。
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# A2A 规范错误码与项目补充的鉴权错误码，均位于 -32000 到 -32099。
TASK_NOT_FOUND = -32001
TASK_NOT_CANCELABLE = -32002
PUSH_NOTIFICATION_NOT_SUPPORTED = -32003
UNSUPPORTED_OPERATION = -32004
CONTENT_TYPE_NOT_SUPPORTED = -32005
UNAUTHENTICATED = -32010
FORBIDDEN = -32011
A2A_DISABLED = -32012

# 规范中的任务终态不能再追加消息或取消。
TERMINAL_STATES = frozenset({"completed", "failed", "canceled", "rejected"})
CANCELABLE_STATES = frozenset({"submitted", "working", "input-required", "auth-required"})
TASK_STATES = frozenset(
    {
        "submitted",
        "working",
        "input-required",
        "completed",
        "failed",
        "canceled",
        "rejected",
        "auth-required",
        "unknown",
    }
)


class JsonRpcError(Exception):
    """携带 JSON-RPC 错误码、可读说明和可选结构化详情。"""

    def __init__(
        self,
        code: int,
        message: str,
        *,
        http_status: int = 200,
        data: Any = None,
    ) -> None:
        """保存错误详情；HTTP 状态只用于鉴权等传输层拒绝。"""
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.data = data


def result_payload(request_id: Any, result: Any) -> dict[str, Any]:
    """构造 JSON-RPC 成功响应，原样回传客户端请求 ID。"""
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def error_payload(
    request_id: Any,
    code: int,
    message: str,
    data: Any = None,
) -> dict[str, Any]:
    """构造 JSON-RPC 错误响应，保持标准 error 对象结构。"""
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def now_iso() -> str:
    """统一使用带 UTC 时区的 ISO 8601 时间，避免客户端按本地时区误判任务年龄。"""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def parse_uuid(value: Any) -> str | None:
    """任务与上下文标识必须是 UUID，拒绝任意字符串污染存储键。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return str(UUID(value.strip()))
    except (TypeError, ValueError):
        return None


def new_message(
    role: str,
    text: str,
    *,
    task_id: str | None = None,
    context_id: str | None = None,
) -> dict[str, Any]:
    """构造 A2A Message；文本为空时保留空字符串，由调用方决定是否允许。"""
    message: dict[str, Any] = {
        "kind": "message",
        "role": role,
        "parts": [{"kind": "text", "text": text}],
        "messageId": str(uuid4()),
    }
    if task_id:
        message["taskId"] = task_id
    if context_id:
        message["contextId"] = context_id
    return message


def new_artifact(
    name: str,
    parts: list[dict[str, Any]],
    *,
    description: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 A2A Artifact，artifactId 在任务范围内唯一。"""
    artifact: dict[str, Any] = {
        "artifactId": str(uuid4()),
        "name": name,
        "parts": parts,
    }
    if description:
        artifact["description"] = description
    if metadata:
        artifact["metadata"] = metadata
    return artifact


def text_part(text: str) -> dict[str, Any]:
    """构造纯文本 Part；调用方负责控制长度。"""
    return {"kind": "text", "text": text}


def data_part(data: dict[str, Any]) -> dict[str, Any]:
    """构造结构化数据 Part，库存、申请状态等查询结果用 JSON 保留字段语义。"""
    return {"kind": "data", "data": data}


def status_update(
    task_id: str,
    context_id: str,
    state: str,
    *,
    message: dict[str, Any] | None = None,
    final: bool = False,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 TaskStatusUpdateEvent；终态事件必须标记 final=true。"""
    status: dict[str, Any] = {"state": state, "timestamp": now_iso()}
    if message:
        status["message"] = message
    event: dict[str, Any] = {
        "kind": "status-update",
        "taskId": task_id,
        "contextId": context_id,
        "status": status,
        "final": final,
    }
    if metadata:
        event["metadata"] = metadata
    return event


def artifact_update(
    task_id: str,
    context_id: str,
    artifact: dict[str, Any],
    *,
    append: bool = False,
    last_chunk: bool = True,
) -> dict[str, Any]:
    """构造 TaskArtifactUpdateEvent，流式文字可复用同一 artifactId 增量追加。"""
    return {
        "kind": "artifact-update",
        "taskId": task_id,
        "contextId": context_id,
        "artifact": artifact,
        "append": append,
        "lastChunk": last_chunk,
    }


def extract_message_text(
    params: dict[str, Any],
    *,
    max_chars: int,
) -> tuple[str, str | None, str | None, dict[str, Any]]:
    """校验并提取 message/send 参数，返回问题文本、taskId、contextId 与原文。"""
    message = params.get("message")
    if not isinstance(message, dict):
        raise JsonRpcError(INVALID_PARAMS, "message/send 必须包含 message 对象。")
    if message.get("kind") not in (None, "message"):
        raise JsonRpcError(INVALID_PARAMS, "message.kind 必须为 message。")
    if message.get("role") != "user":
        raise JsonRpcError(INVALID_PARAMS, "A2A 客户端消息的 role 必须为 user。")
    message_id = message.get("messageId")
    if not isinstance(message_id, str) or not message_id.strip():
        raise JsonRpcError(INVALID_PARAMS, "message.messageId 必须是非空字符串。")
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        raise JsonRpcError(INVALID_PARAMS, "message.parts 必须是非空数组。")

    texts: list[str] = []
    data_parts: list[dict[str, Any]] = []
    for part in parts:
        if not isinstance(part, dict):
            raise JsonRpcError(INVALID_PARAMS, "message.parts 中的每一项必须是对象。")
        kind = part.get("kind")
        if kind == "text":
            text = part.get("text")
            if not isinstance(text, str):
                raise JsonRpcError(INVALID_PARAMS, "text part 必须包含字符串 text。")
            texts.append(text)
        elif kind == "data":
            data = part.get("data")
            if not isinstance(data, dict):
                raise JsonRpcError(INVALID_PARAMS, "data part 必须包含 JSON 对象 data。")
            data_parts.append(data)
        elif kind == "file":
            raise JsonRpcError(
                CONTENT_TYPE_NOT_SUPPORTED,
                "当前采购助手只接收 text/data part，不接收文件上传。",
            )
        else:
            raise JsonRpcError(INVALID_PARAMS, f"不支持的 message part 类型：{kind}")

    query = "\n".join(item.strip() for item in texts if item.strip())
    if not query and data_parts:
        query = json.dumps(data_parts, ensure_ascii=False)
    if not query:
        raise JsonRpcError(INVALID_PARAMS, "message.parts 至少需要一段非空文本或数据。")
    if len(query) > max_chars:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"消息长度超过上限 {max_chars} 字符，请缩短后重试。",
        )

    task_id = message.get("taskId")
    if task_id is not None:
        task_id = parse_uuid(task_id)
        if task_id is None:
            raise JsonRpcError(INVALID_PARAMS, "message.taskId 必须是 UUID。")
    context_id = message.get("contextId")
    if context_id is not None:
        context_id = parse_uuid(context_id)
        if context_id is None:
            raise JsonRpcError(INVALID_PARAMS, "message.contextId 必须是 UUID。")
    return query, task_id, context_id, message
