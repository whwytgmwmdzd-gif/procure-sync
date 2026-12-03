"""未来 Agent 工具的数据边界；尚未注册任何可执行工具。"""

from typing import Any

import httpx


class BusinessAPI:
    """所有业务读取经 NestJS HTTP 接口，由原服务检查会话权限。"""

    def __init__(self, client: httpx.AsyncClient, base_url: str):
        """仅接受服务端配置地址，工具不能选择任意外部主机。"""
        # 复用带超时的 HTTP 客户端。
        self.client = client
        # 固定业务 API 根路径，不向数据库层暴露业务连接。
        self.base_url = base_url.rstrip("/")

    async def get(self, path: str, authorization: str, params: dict | None = None) -> Any:
        """调用方必须转发当前用户凭据，禁止使用管理员固定令牌代替。"""
        if not path.startswith("/") or ".." in path or ":" in path or path.startswith("//"):
            raise ValueError("业务工具只能使用预定义的相对接口路径")
        response = await self.client.get(
            self.base_url + path,
            headers={"Authorization": authorization},
            params=params,
        )
        response.raise_for_status()
        return response.json()
