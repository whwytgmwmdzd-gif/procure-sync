"""Skill 运行时模型：知识范围、工具白名单与提示词版本标识。"""

from dataclasses import dataclass
from typing import Any

# 记忆与转人工属于会话基础能力，不因技能白名单被拦截，避免破坏既有链路。
ALWAYS_AVAILABLE_TOOLS = frozenset({"remember_user_memory", "request_human_handoff"})


@dataclass(frozen=True)
class KnowledgeScope:
    """技能可检索的知识范围；各维度之间为 AND，维度内列表为 OR。"""

    # 文档类别，对应 ai.documents.meta->>'category'。
    categories: tuple[str, ...] = ()
    # 文档标签，对应 meta.tags 数组；兼容旧数据的字符串标签。
    tags: tuple[str, ...] = ()
    # 文档归属部门，优先读正式 department 列，空值时回退 meta.department。
    departments: tuple[str, ...] = ()
    # 精确文档 ID 列表，用于把技能限定在少量指定文档上。
    document_ids: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        """没有配置任何维度时不额外裁剪，沿用现有检索可见范围。"""
        return not (
            self.categories or self.tags or self.departments or self.document_ids
        )

    def as_dict(self) -> dict[str, list[str]]:
        """输出 API 使用的规范化列表结构，空维度直接省略。"""
        result: dict[str, list[str]] = {}
        if self.categories:
            result["categories"] = list(self.categories)
        if self.tags:
            result["tags"] = list(self.tags)
        if self.departments:
            result["departments"] = list(self.departments)
        if self.document_ids:
            result["document_ids"] = list(self.document_ids)
        return result

    def summary(self) -> str:
        """生成面向页面的中文摘要，帮助用户在技能入口理解知识边界。"""
        parts: list[str] = []
        if self.categories:
            parts.append("类别：" + "、".join(self.categories))
        if self.tags:
            parts.append("标签：" + "、".join(self.tags))
        if self.departments:
            parts.append("部门：" + "、".join(self.departments))
        if self.document_ids:
            parts.append(f"指定文档 {len(self.document_ids)} 篇")
        return "；".join(parts) if parts else "全部已授权知识库文档"

    def matches(self, document: dict[str, Any]) -> bool:
        """单文档范围判断，语义与数据库召回 SQL 保持一致，便于测试与展示。"""
        meta = document.get("meta") if isinstance(document.get("meta"), dict) else {}
        if self.categories:
            category = str(meta.get("category") or "").strip()
            if category not in self.categories:
                return False
        if self.tags:
            raw_tags = meta.get("tags")
            if isinstance(raw_tags, list):
                tags = {str(item).strip() for item in raw_tags if str(item).strip()}
            elif isinstance(raw_tags, str) and raw_tags.strip():
                tags = {raw_tags.strip()}
            else:
                tags = set()
            if not tags.intersection(self.tags):
                return False
        if self.departments:
            department = str(document.get("department") or "").strip()
            if not department:
                department = str(meta.get("department") or "").strip()
            if department not in self.departments:
                return False
        if self.document_ids:
            document_id = str(
                document.get("id") or document.get("document_id") or ""
            ).strip()
            if document_id not in self.document_ids:
                return False
        return True


@dataclass(frozen=True)
class SkillTemplate:
    """一个版本化 Skill 模板；运行时只使用加载校验后的不可变副本。"""

    # 稳定技能标识，聊天请求通过 skill_id 选择。
    id: str
    # 展示名称，页面下拉与提示词共用。
    name: str
    # 一句话简介，技能列表与前端选择入口展示。
    description: str
    # 模板版本号，写入 prompt 版本与观测元数据便于回放。
    version: str
    # 技能专属提示词，会与基础系统提示词组合后发送给模型。
    system_prompt: str
    # 允许模型调用或暴露的业务工具白名单。
    allowed_tools: tuple[str, ...] = ()
    # 技能可召回的知识范围，与文档鉴权为 AND 关系。
    knowledge_scope: KnowledgeScope = KnowledgeScope()
    # 可选的触发词，用于文案提示与原理解释，不代替用户显式选择。
    triggers: tuple[str, ...] = ()
    # 可选的示例问题，便于文档和页面展示技能适用场景。
    examples: tuple[str, ...] = ()
    # 模板是否启用；停用后不进入列表，聊天选择也会被拒绝。
    enabled: bool = True

    @property
    def prompt_label(self) -> str:
        """提示词版本片段，例如 skill.purchase-request-assistant@1.0.0。"""
        return f"skill.{self.id}@{self.version}"

    def allows_tool(self, name: str) -> bool:
        """工具白名单判断；基础会话工具始终放行以保留记忆与转人工链路。"""
        return name in self.allowed_tools or name in ALWAYS_AVAILABLE_TOOLS

    def public_view(self) -> dict[str, Any]:
        """列表接口返回的摘要，不暴露系统提示词全文。"""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "allowed_tools": list(self.allowed_tools),
            "knowledge_scope": self.knowledge_scope.as_dict(),
            "knowledge_scope_summary": self.knowledge_scope.summary(),
            "enabled": self.enabled,
        }
