"""Agent 工具访问业务数据的唯一边界，全部经 NestJS HTTP 接口。"""

from typing import Any

import httpx


class BusinessError(Exception):
    """把业务接口失败转换为模型可理解的结构化错误。"""

    def __init__(self, code: str, message: str, status_code: int | None = None):
        """保留错误码与 HTTP 状态，调用层不直接暴露上游响应体。"""
        super().__init__(message)
        # 错误码进入工具返回结构与 trace，便于前端和评估稳定断言。
        self.code = code
        # 面向模型和用户的中文说明。
        self.message = message
        # HTTP 状态仅用于排障，不包含响应正文。
        self.status_code = status_code


def _response_message(response: httpx.Response) -> str:
    """读取 NestJS 的 message 字段，兼容字符串数组并限制长度。"""
    try:
        body = response.json()
    except ValueError:
        return ""
    message = body.get("message") if isinstance(body, dict) else None
    if isinstance(message, list):
        message = "；".join(str(item) for item in message)
    return str(message).strip()[:500] if message else ""


def _raise_for_business_error(response: httpx.Response) -> None:
    """按状态码生成稳定中文错误，避免把上游鉴权细节透给模型。"""
    if response.status_code < 400:
        return
    status = response.status_code
    detail = _response_message(response)
    if status == 401:
        raise BusinessError(
            "unauthorized", "登录已失效或未提供有效登录凭据，请重新登录后再试。", status
        )
    if status == 403:
        suffix = f"：{detail}" if detail else "。"
        raise BusinessError("forbidden", f"当前账号无权执行该操作{suffix}", status)
    if status == 404:
        raise BusinessError("not_found", detail or "没有找到对应的业务数据。", status)
    if status in (408, 504):
        raise BusinessError("timeout", "业务服务响应超时，请稍后重试。", status)
    if status >= 500:
        raise BusinessError("business_unavailable", "业务服务暂时不可用，请稍后重试。", status)
    raise BusinessError(
        "business_rejected", detail or f"业务服务拒绝了请求（HTTP {status}）。", status
    )


class BusinessAPI:
    """所有业务读写经 NestJS HTTP 接口，由原服务检查会话权限。"""

    def __init__(self, client: httpx.AsyncClient, base_url: str):
        """仅接受服务端配置地址，工具不能选择任意外部主机。"""
        # 复用带超时的 HTTP 客户端。
        self.client = client
        # 固定业务 API 根路径，不向数据库层暴露业务连接。
        self.base_url = base_url.rstrip("/")

    def _validate_path(self, path: str) -> None:
        """只允许注册表内预定义的相对路径，拒绝绝对地址和路径穿越。"""
        if not path.startswith("/") or ".." in path or ":" in path or path.startswith("//"):
            raise ValueError("业务工具只能使用预定义的相对接口路径")

    async def request(
        self,
        method: str,
        path: str,
        authorization: str,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        """统一附加当前用户凭据，并把 HTTP 失败转换为 BusinessError。"""
        self._validate_path(path)
        if not authorization:
            raise BusinessError(
                "unauthorized", "缺少登录凭据，无法访问采购业务数据，请先登录。", 401
            )
        response = await self.client.request(
            method,
            self.base_url + path,
            headers={"Authorization": authorization},
            params=params,
            json=json,
        )
        _raise_for_business_error(response)
        if response.status_code == 204:
            return None
        return response.json()

    async def get(self, path: str, authorization: str, params: dict | None = None) -> Any:
        """调用方必须转发当前用户凭据，禁止使用管理员固定令牌代替。"""
        return await self.request("GET", path, authorization, params=params)

    async def session(self, authorization: str) -> dict[str, Any]:
        """读取当前登录账号，供 AI 侧解析角色权限与审计身份。"""
        return await self.get("/auth/session", authorization)

    async def post(self, path: str, authorization: str, payload: dict) -> Any:
        """写入接口同样复用当前用户凭据，权限由 NestJS 判断。"""
        return await self.request("POST", path, authorization, json=payload)
