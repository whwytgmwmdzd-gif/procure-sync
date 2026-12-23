"""知识库文档访问控制：把当前登录身份转换为召回阶段可用的过滤条件。"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any

from app.tools.permissions import (
    KNOWLEDGE_MANAGE,
    KNOWLEDGE_VIEW,
    permissions_for_user,
)

# 中国标准时间没有夏令时，固定偏移避免 Windows 缺少 tzdata 时解析失败。
CHINA_TIMEZONE = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class AccessContext:
    """当前请求的文档检索身份；匿名访问只可获得全员可见文档。"""

    # 用户 ID，仅用于审计和测试，不写入检索结果。
    user_id: str = ""
    # 角色编码，对应文档 visibility_roles。
    role: str = ""
    # 用户所属部门，对应文档 visibility_departments。
    department: str = ""
    # 管理员或知识库管理员可查看全部已发布文档，但仍不能检索未发布文档。
    is_admin: bool = False


def access_context_for_user(user: dict[str, Any] | None) -> AccessContext:
    """从 NestJS /auth/session 返回结构构造访问上下文；匿名时保持空权限。"""
    if not user:
        return AccessContext()
    role = str(user.get("role") or "").strip()
    department = str(user.get("department") or "").strip()
    permissions = permissions_for_user(user)
    return AccessContext(
        user_id=str(user.get("id") or "").strip(),
        role=role,
        department=department,
        is_admin=role == "admin" or KNOWLEDGE_MANAGE in permissions,
    )


def can_view_knowledge(user: dict[str, Any] | None) -> bool:
    """知识库管理页读取权限：拥有管理权限时也允许查看，避免角色只授权按钮权限时无法进入列表。"""
    if not user:
        return False
    permissions = permissions_for_user(user)
    return (
        str(user.get("role") or "") == "admin"
        or KNOWLEDGE_VIEW in permissions
        or KNOWLEDGE_MANAGE in permissions
    )


def can_manage_knowledge(user: dict[str, Any] | None) -> bool:
    """知识库写操作权限：管理员或拥有 knowledge:manage 的角色。"""
    if not user:
        return False
    return str(user.get("role") or "") == "admin" or KNOWLEDGE_MANAGE in permissions_for_user(user)


def published_document_sql(alias: str = "d") -> str:
    """返回召回阶段必须满足的发布与生效条件，兼容旧 meta 中的生效日期。"""
    return f"""
        {alias}.status = 'published'
        AND ({alias}.effective_from IS NULL OR {alias}.effective_from <= now())
        AND (
            NULLIF({alias}.meta->>'effective_from', '') IS NULL
            OR {alias}.meta->>'effective_from' !~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}'
            OR LEFT({alias}.meta->>'effective_from', 10) <= to_char(now(), 'YYYY-MM-DD')
        )
        AND ({alias}.expires_at IS NULL OR {alias}.expires_at > now())
    """


def visibility_sql(alias: str = "d", access: AccessContext | None = None) -> tuple[str, tuple]:
    """生成文档适用范围 SQL 片段与绑定参数，确保过滤发生在数据库召回阶段。"""
    current = access or AccessContext()
    roles = [current.role] if current.role else []
    departments = [current.department] if current.department else []
    clause = f"""
        (
            {alias}.visibility_scope = 'all'
            OR %s
            OR (
                {alias}.visibility_scope = 'roles'
                AND {alias}.visibility_roles && %s::text[]
            )
            OR (
                {alias}.visibility_scope = 'departments'
                AND {alias}.visibility_departments && %s::text[]
            )
        )
    """
    return clause, (current.is_admin, roles, departments)


def normalize_identifier_list(values: list[str] | tuple[str, ...] | None) -> list[str]:
    """清理角色/部门列表，去空白、去重并限制单次长度。"""
    cleaned: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text[:128])
    if len(cleaned) > 100:
        raise ValueError("可见范围列表最多 100 项")
    return cleaned


def knowledge_scope_sql(alias: str = "d", scope: Any | None = None) -> tuple[str, tuple]:
    """生成技能知识范围过滤 SQL 与绑定参数；未配置范围时不裁剪。

    各维度之间使用 AND，维度内列表使用 OR；调用方把结果与文档鉴权 SQL
    继续以 AND 相连，保证无权限文档即使落在技能范围内也不会被召回。
    """
    if scope is None or scope.is_empty:
        return "TRUE", ()
    clauses: list[str] = []
    params: list[Any] = []
    if scope.categories:
        clauses.append(f"COALESCE({alias}.meta->>'category', '') = ANY(%s::text[])")
        params.append(list(scope.categories))
    if scope.tags:
        clauses.append(
            f"""(CASE WHEN jsonb_typeof({alias}.meta->'tags') = 'array'
                THEN ({alias}.meta->'tags') ?| %s::text[]
                ELSE COALESCE({alias}.meta->>'tags', '') = ANY(%s::text[])
            END)"""
        )
        params.extend([list(scope.tags), list(scope.tags)])
    if scope.departments:
        clauses.append(
            f"COALESCE(NULLIF({alias}.department, ''), {alias}.meta->>'department', '') "
            "= ANY(%s::text[])"
        )
        params.append(list(scope.departments))
    if scope.document_ids:
        clauses.append(f"{alias}.id::text = ANY(%s::text[])")
        params.append(list(scope.document_ids))
    return "(" + " AND ".join(clauses) + ")", tuple(params)


def normalize_visibility(
    scope: str | None,
    roles: list[str] | tuple[str, ...] | None,
    departments: list[str] | tuple[str, ...] | None,
) -> tuple[str, list[str], list[str]]:
    """校验适用范围；受限范围必须至少配置一个角色或部门。"""
    normalized_scope = (scope or "all").strip().lower()
    if normalized_scope not in {"all", "roles", "departments"}:
        raise ValueError("visibility_scope 只支持 all、roles、departments")
    normalized_roles = normalize_identifier_list(roles)
    normalized_departments = normalize_identifier_list(departments)
    if normalized_scope == "all":
        return "all", [], []
    if normalized_scope == "roles":
        if not normalized_roles:
            raise ValueError("按角色限制时必须至少选择一个角色")
        return "roles", normalized_roles, []
    if not normalized_departments:
        raise ValueError("按部门限制时必须至少选择一个部门")
    return "departments", [], normalized_departments


def parse_optional_timestamp(value: str | datetime | None, *, field_name: str) -> datetime | None:
    """把 YYYY-MM-DD 或 ISO 时间转换为带时区时间，未写时区按北京时间处理。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            if len(text) == 10:
                parsed = datetime.combine(datetime.fromisoformat(text).date(), time.min)
            else:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"{field_name} 必须是 YYYY-MM-DD 或 ISO 8601 时间") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CHINA_TIMEZONE)
    return parsed.astimezone(timezone.utc)


def document_visibility_matches(
    document: dict[str, Any],
    access: AccessContext | None = None,
) -> bool:
    """用于单元测试和单条详情检查的可见性判断，语义与 visibility_sql 保持一致。"""
    current = access or AccessContext()
    scope = str(document.get("visibility_scope") or "all")
    if scope == "all" or current.is_admin:
        return True
    if scope == "roles":
        return bool(current.role) and current.role in (document.get("visibility_roles") or [])
    if scope == "departments":
        return bool(current.department) and current.department in (
            document.get("visibility_departments") or []
        )
    return False
