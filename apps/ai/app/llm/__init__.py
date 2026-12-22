"""模型适配层：业务层只依赖 ChatAdapter 协议，不感知供应商差异。"""

from app.llm.base import ChatAdapter
from app.llm.openai_compat import OpenAICompatAdapter


def get_adapter(provider: str) -> ChatAdapter:
    """按配置返回模型适配器；未实现的供应商在启动阶段直接报错。"""
    if provider == "openai_compat":
        return OpenAICompatAdapter()
    raise ValueError(f"不支持的模型供应商：{provider}")


__all__ = ["ChatAdapter", "OpenAICompatAdapter", "get_adapter"]
