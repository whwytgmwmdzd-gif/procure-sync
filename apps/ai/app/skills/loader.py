"""从仓库 YAML 加载 Skill 模板，并在启动阶段严格校验字段与工具名。"""

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.skills.models import ALWAYS_AVAILABLE_TOOLS, KnowledgeScope, SkillTemplate
from app.tools.permissions import permissions_for_user
from app.tools.registry import ToolSpec

logger = logging.getLogger(__name__)

# 单个模板文件允许的字段集合由 Pydantic 严格校验，未知字段直接报错。
SKILL_ID_PATTERN = r"^[a-z][a-z0-9_-]{1,63}$"
VERSION_PATTERN = r"^\d+\.\d+(\.\d+)?$"


class SkillValidationError(ValueError):
    """Skill 模板校验失败，错误信息包含文件名与具体原因。"""


class SkillNotFoundError(LookupError):
    """按 id 查询技能失败，路由层转换为明确的 404 错误。"""


def _normalize_string_list(value: Any, field_name: str, *, limit: int = 50) -> list[str]:
    """校验字符串数组：拒绝非数组、空白项、重复项与超长列表。"""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field_name} 必须是字符串数组")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{field_name} 只能包含字符串")
        text = item.strip()
        if not text:
            raise ValueError(f"{field_name} 不能包含空白项")
        if len(text) > 128:
            raise ValueError(f"{field_name} 单项长度不能超过 128 个字符")
        if text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    if len(cleaned) > limit:
        raise ValueError(f"{field_name} 最多允许 {limit} 项")
    return cleaned


class KnowledgeScopeInput(BaseModel):
    """YAML 中 knowledge_scope 的输入结构，未知字段直接拒绝。"""

    model_config = ConfigDict(extra="forbid")

    # 文档类别列表，维度内为 OR。
    categories: list[str] = Field(default_factory=list)
    # 文档标签列表，维度内为 OR。
    tags: list[str] = Field(default_factory=list)
    # 文档归属部门列表，维度内为 OR。
    departments: list[str] = Field(default_factory=list)
    # 精确文档 ID 列表，每项必须是 UUID。
    document_ids: list[str] = Field(default_factory=list)

    @field_validator("categories", "tags", "departments", mode="before")
    @classmethod
    def validate_text_lists(cls, value: Any, info: Any) -> list[str]:
        """统一清理文本维度，保留出现顺序并去重。"""
        return _normalize_string_list(value, str(info.field_name))

    @field_validator("document_ids", mode="before")
    @classmethod
    def validate_document_ids(cls, value: Any) -> list[str]:
        """文档 ID 必须是 UUID，避免无效过滤条件让检索静默为空。"""
        cleaned = _normalize_string_list(value, "document_ids")
        for item in cleaned:
            try:
                UUID(item)
            except ValueError as error:
                raise ValueError(f"document_ids 包含非法 UUID：{item}") from error
        return cleaned


class SkillTemplateInput(BaseModel):
    """单个 Skill YAML 模板的输入结构，字段不合法时在加载阶段失败。"""

    model_config = ConfigDict(extra="forbid")

    # 小写稳定标识，避免与 URL 与文件名产生歧义。
    id: str = Field(min_length=2, max_length=64, pattern=SKILL_ID_PATTERN)
    # 展示名称。
    name: str = Field(min_length=1, max_length=80)
    # 一句话简介。
    description: str = Field(min_length=1, max_length=300)
    # 版本号，支持 1.0 与 1.0.0 两种格式，YAML 中需写成字符串。
    version: str = Field(pattern=VERSION_PATTERN)
    # 技能提示词，不允许为空或纯空白。
    system_prompt: str = Field(min_length=1, max_length=6000)
    # 允许调用的工具名，加载时与工具注册表逐一比对。
    allowed_tools: list[str] = Field(default_factory=list, max_length=30)
    # 知识范围，缺省时不额外裁剪。
    knowledge_scope: KnowledgeScopeInput = Field(default_factory=KnowledgeScopeInput)
    # 可选触发词。
    triggers: list[str] = Field(default_factory=list)
    # 可选示例问题。
    examples: list[str] = Field(default_factory=list)
    # 是否启用，默认启用。
    enabled: bool = True

    @field_validator("name", "description", "system_prompt", mode="before")
    @classmethod
    def strip_required_text(cls, value: Any, info: Any) -> str:
        """去掉首尾空白后再校验必填，防止空提示词混入运行时。"""
        if not isinstance(value, str):
            raise ValueError(f"{info.field_name} 必须是字符串")
        text = value.strip()
        if not text:
            raise ValueError(f"{info.field_name} 不能为空")
        return text

    @field_validator("allowed_tools", mode="before")
    @classmethod
    def validate_allowed_tools(cls, value: Any) -> list[str]:
        """工具名去重并限制数量，未知工具由加载器对照注册表校验。"""
        return _normalize_string_list(value, "allowed_tools", limit=30)

    @field_validator("triggers", "examples", mode="before")
    @classmethod
    def validate_optional_text_lists(cls, value: Any, info: Any) -> list[str]:
        """触发词与示例只作为展示信息，仍限制数量与长度防止模板膨胀。"""
        return _normalize_string_list(value, str(info.field_name), limit=20)


def _known_tools() -> dict[str, ToolSpec]:
    """延迟导入工具注册表，避免 skills 包与工具模块产生循环依赖。"""
    from app.tools.handlers import HANDLERS
    from app.tools.registry import build_registry

    return build_registry(HANDLERS, 8.0)


class SkillRegistry:
    """已加载技能的只读注册表，同时负责按当前用户可用范围过滤。"""

    def __init__(self, skills: list[SkillTemplate], tools: dict[str, ToolSpec]):
        """按加载顺序保存技能，并保留工具定义用于权限可用性判断。"""
        self._skills: dict[str, SkillTemplate] = {item.id: item for item in skills}
        self._tools = tools

    @property
    def skills(self) -> tuple[SkillTemplate, ...]:
        """按模板文件顺序返回全部技能，包含停用项供校验与排障。"""
        return tuple(self._skills.values())

    def get(self, skill_id: str) -> SkillTemplate | None:
        """按 id 读取技能；未知 id 返回 None 由调用方给出清晰错误。"""
        return self._skills.get(skill_id)

    def require(self, skill_id: str) -> SkillTemplate:
        """按 id 强制读取技能，缺失时抛出可转换 404 的异常。"""
        skill = self.get(skill_id)
        if skill is None:
            raise SkillNotFoundError(f"技能不存在：{skill_id}")
        return skill

    def available_for(self, user: dict[str, Any] | None) -> list[SkillTemplate]:
        """返回当前账号可用技能：启用的模板且全部白名单工具均被权限矩阵允许。"""
        permissions = permissions_for_user(user)
        authenticated = bool(str((user or {}).get("id") or ""))
        items: list[SkillTemplate] = []
        for skill in self._skills.values():
            if skill.enabled and self._allowed_for_user(skill, permissions, authenticated):
                items.append(skill)
        return items

    def is_available(self, skill: SkillTemplate, user: dict[str, Any] | None) -> bool:
        """判断指定技能是否在当前账号可用范围内。"""
        return any(item.id == skill.id for item in self.available_for(user))

    def _allowed_for_user(
        self,
        skill: SkillTemplate,
        permissions: frozenset[str],
        authenticated: bool,
    ) -> bool:
        """逐个校验业务白名单工具；基础会话工具不参与可用性门槛。"""
        for name in skill.allowed_tools:
            if name in ALWAYS_AVAILABLE_TOOLS:
                continue
            spec = self._tools.get(name)
            if spec is None or not spec.allowed(
                permissions, authenticated=authenticated
            ):
                return False
        return True


def _validation_message(error: ValidationError) -> str:
    """把 Pydantic 校验错误压缩成带字段路径的中文说明。"""
    parts: list[str] = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ())) or "模板"
        parts.append(f"{location}: {item.get('msg', '格式错误')}")
    return "；".join(parts)


def load_skills(
    directory: str | Path | None = None,
    *,
    tools: dict[str, ToolSpec] | None = None,
) -> SkillRegistry:
    """加载目录下全部 YAML Skill 模板；任一模板非法时整体报错避免带病启动。"""
    base = Path(directory).expanduser() if directory else Path(__file__).resolve().parent
    if not base.is_dir():
        raise SkillValidationError(f"Skill 模板目录不存在：{base}")
    known_tools = tools or _known_tools()
    files = sorted([*base.glob("*.yaml"), *base.glob("*.yml")])
    loaded: list[SkillTemplate] = []
    seen: dict[str, str] = {}
    for path in files:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
            raise SkillValidationError(f"{path.name} 读取或解析失败：{error}") from error
        if not isinstance(raw, dict):
            raise SkillValidationError(f"{path.name} 顶层必须是 YAML 对象")
        try:
            data = SkillTemplateInput.model_validate(raw)
        except ValidationError as error:
            raise SkillValidationError(
                f"{path.name} 字段校验失败：{_validation_message(error)}"
            ) from error
        unknown_tools = [name for name in data.allowed_tools if name not in known_tools]
        if unknown_tools:
            raise SkillValidationError(
                f"{path.name} 引用了未知工具：{', '.join(unknown_tools)}"
            )
        if data.id in seen:
            raise SkillValidationError(
                f"{path.name} 的技能 id「{data.id}」与 {seen[data.id]} 重复"
            )
        seen[data.id] = path.name
        scope = data.knowledge_scope
        loaded.append(
            SkillTemplate(
                id=data.id,
                name=data.name,
                description=data.description,
                version=data.version,
                system_prompt=data.system_prompt,
                allowed_tools=tuple(data.allowed_tools),
                knowledge_scope=KnowledgeScope(
                    categories=tuple(scope.categories),
                    tags=tuple(scope.tags),
                    departments=tuple(scope.departments),
                    document_ids=tuple(scope.document_ids),
                ),
                triggers=tuple(data.triggers),
                examples=tuple(data.examples),
                enabled=data.enabled,
            )
        )
    logger.info("已加载 %d 个 Skill 模板：%s", len(loaded), base)
    return SkillRegistry(loaded, known_tools)


@lru_cache(maxsize=8)
def _cached_registry(directory: str) -> SkillRegistry:
    """缓存已校验的模板目录，避免每轮请求重复读取 YAML。"""
    return load_skills(directory or None)


def get_skill_registry(directory: str | None = None) -> SkillRegistry:
    """返回指定目录或仓库内置模板的注册表，非法模板在首次加载时抛出异常。"""
    return _cached_registry(str(directory or ""))


def reset_skill_registry_cache() -> None:
    """清空模板缓存，供测试或热更新配置后重新校验模板。"""
    _cached_registry.cache_clear()
