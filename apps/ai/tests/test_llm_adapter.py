"""覆盖模型适配器端口与提示词版本注册表。"""

import pytest

from app.agent import nodes
from app.llm import OpenAICompatAdapter, get_adapter
from app.prompts import SYSTEM_PROMPT_SPEC, TOOL_PROMPT_SPEC, prompt_versions
from app.services import rag


def test_nodes_no_longer_owns_provider_protocol():
    """图节点不再直接拼模型协议，供应商差异收敛到适配器。"""
    assert not hasattr(nodes, "_stream_completion")
    assert isinstance(get_adapter("openai_compat"), OpenAICompatAdapter)
    with pytest.raises(ValueError):
        get_adapter("unknown_provider")


def test_prompt_registry_is_source_of_truth():
    """注入模型的文本来自版本化注册表，评估报告使用同一版本号。"""
    assert rag.SYSTEM_PROMPT == SYSTEM_PROMPT_SPEC.text
    assert rag.TOOL_PROMPT == TOOL_PROMPT_SPEC.text
    assert SYSTEM_PROMPT_SPEC.label.startswith("procure.assistant.system@")
    assert TOOL_PROMPT_SPEC.label.startswith("procure.assistant.tools@")
    assert prompt_versions()[SYSTEM_PROMPT_SPEC.id] == SYSTEM_PROMPT_SPEC.version
