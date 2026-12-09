"""Agent 编排层对外暴露的稳定错误。"""


class AgentUpstreamError(Exception):
    """模型服务不可用或返回非法数据时使用的稳定错误。"""

    def __init__(self, code: str, message: str):
        """错误码进入 SSE，message 可直接展示给用户。"""
        super().__init__(message)
        self.code = code
        self.message = message
