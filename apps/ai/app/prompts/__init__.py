"""提示词注册表：版本化系统提示，评估与日志都引用同一版本号。"""

from app.prompts.registry import (
    SYSTEM_PROMPT_SPEC,
    TOOL_PROMPT_SPEC,
    PromptSpec,
    prompt_version_for,
    prompt_versions,
)

__all__ = [
    "SYSTEM_PROMPT_SPEC",
    "TOOL_PROMPT_SPEC",
    "PromptSpec",
    "prompt_version_for",
    "prompt_versions",
]
