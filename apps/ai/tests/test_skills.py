"""Skill 模板体系测试：加载校验、运行时约束、权限叠加与列表 API。"""

import asyncio
import importlib
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import app
from app.prompts import prompt_version_for
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.confirmations import ConfirmationStore
from app.services.documents import search_documents
from app.services.embedding import HashEmbedding
from app.services.knowledge_access import (
    AccessContext,
    document_visibility_matches,
    knowledge_scope_sql,
)
from app.services.observability import RunObserver
from app.services.rag import build_messages, retrieve_sources
from app.services.tool_audit import ToolAuditStore
from app.services.tool_receipts import ToolReceiptStore
from app.skills import (
    KnowledgeScope,
    SkillValidationError,
    get_skill_registry,
    load_skills,
    reset_skill_registry_cache,
)
from app.tools.handlers import HANDLERS, ToolContext
from app.tools.permissions import ALL_PERMISSIONS
from app.tools.registry import build_registry
from app.tools.runtime import ToolRuntime

AUTH = {"Authorization": "Bearer applicant-token"}
APPLICANT_SESSION = {
    "id": "u-applicant",
    "displayName": "采购申请人",
    "role": "buyer",
    "department": "采购部",
    "permissions": [
        "inventory:view",
        "suppliers:view",
        "purchase-requests:view",
        "purchase-requests:create",
    ],
}
APPROVER_SESSION = {
    "id": "u-approver",
    "displayName": "财务审批员",
    "role": "approver",
    "department": "财务部",
    "permissions": [
        "inventory:view",
        "suppliers:view",
        "purchase-requests:view",
        "purchase-requests:create",
        "orders:view",
        "rfqs:view",
        "invoices:view",
        "payments:view",
        "approvals:view",
        "approvals:approve",
        "approvals:reject",
    ],
}
ADMIN_SESSION = {"id": "u-admin", "displayName": "管理员", "role": "admin"}
SESSION_BY_TOKEN = {
    "applicant-token": APPLICANT_SESSION,
    "approver-token": APPROVER_SESSION,
    "admin-token": ADMIN_SESSION,
}


class FakeCursor:
    """最小游标替身，按预设行返回查询结果。"""

    def __init__(self, rows: list[dict] | None = None):
        """保存模拟行集合。"""
        self.rows = rows or []

    async def fetchall(self):
        """返回全部模拟行。"""
        return list(self.rows)


class FakeConnection:
    """记录 SQL 与参数的连接替身，用于验证召回过滤条件。"""

    def __init__(self, handler=None):
        """保存可选处理器并初始化执行记录。"""
        self.handler = handler
        self.executed: list[tuple[str, tuple]] = []

    async def execute(self, sql: str, params: tuple | None = None):
        """记录实际执行的 SQL 与绑定参数。"""
        self.executed.append((sql, tuple(params or ())))
        if self.handler is not None:
            return self.handler(sql, params)
        return FakeCursor()


class FakePool:
    """连接池替身，每次借用都返回同一模拟连接。"""

    def __init__(self, connection: FakeConnection):
        """保存共享连接。"""
        self._connection = connection

    @asynccontextmanager
    async def connection(self):
        """提供异步连接上下文。"""
        yield self._connection


def _write_skill(directory: Path, filename: str, **overrides: Any) -> Path:
    """在临时目录写入一个最小合法模板，再用覆盖字段构造异常用例。"""
    data: dict[str, Any] = {
        "id": "sample-skill",
        "name": "示例技能",
        "description": "用于校验加载规则的示例技能。",
        "version": "1.0.0",
        "system_prompt": "你是示例技能助手，只依据授权知识回答。",
        "allowed_tools": ["get_inventory"],
        "knowledge_scope": {"categories": ["采购流程"]},
        "enabled": True,
    }
    data.update(overrides)
    path = directory / filename
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


def _session_handler(
    captured: dict[str, Any] | None = None,
    llm_reply: str = 'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n',
):
    """统一模拟 NestJS 会话与 OpenAI 兼容模型请求。"""

    def handler(request: httpx.Request) -> httpx.Response:
        """按路径分流，测试全程不访问外网。"""
        if request.url.path.endswith("/auth/session"):
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            user = SESSION_BY_TOKEN.get(token)
            if user is None:
                return httpx.Response(401, json={"code": "unauthorized", "message": "未登录"})
            return httpx.Response(200, json=user)
        if request.url.path.endswith("/chat/completions"):
            if captured is not None:
                captured.setdefault("bodies", []).append(json.loads(request.content))
            return httpx.Response(200, text=llm_reply)
        return httpx.Response(404, json={"message": "not found"})

    return handler


def _install_chat_env(
    client: TestClient,
    handler: Any = None,
    **settings_overrides: Any,
):
    """替换测试应用配置与网络替身，返回需要恢复的原始对象。"""
    original_http = app.state.http
    original_settings = app.state.settings
    original_pool = app.state.pool
    settings_values: dict[str, Any] = {
        "llm_api_key": SecretStr("test-key"),
        "agent_timeout_seconds": 10,
    }
    settings_values.update(settings_overrides)
    app.state.settings = Settings(**settings_values)
    app.state.http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler or _session_handler())
    )
    # 聊天单测不连接真实数据库，避免 Windows 连接池等待。
    app.state.pool = None
    app.state.confirmations = ConfirmationStore(300)
    return original_http, original_settings, original_pool


def _restore_chat_env(original: tuple[Any, Any, Any]) -> None:
    """关闭测试网络替身并还原应用状态。"""
    original_http, original_settings, original_pool = original
    asyncio.run(app.state.http.aclose())
    app.state.http = original_http
    app.state.settings = original_settings
    app.state.pool = original_pool


def test_loader_rejects_duplicate_id_unknown_fields_tools_and_empty_prompt(tmp_path):
    """非法模板必须指出具体文件与原因，禁止带病进入运行时。"""
    cases = [
        ("unknown_field", {"extra_field": "x"}, "extra_field"),
        ("unknown_tool", {"allowed_tools": ["not_a_tool"]}, "未知工具"),
        ("empty_prompt", {"system_prompt": "   "}, "不能为空"),
        (
            "unknown_scope_field",
            {"knowledge_scope": {"category": ["采购流程"]}},
            "category",
        ),
        (
            "bad_document_id",
            {"knowledge_scope": {"document_ids": ["not-uuid"]}},
            "非法 UUID",
        ),
    ]
    for name, override, expected in cases:
        directory = tmp_path / name
        directory.mkdir()
        _write_skill(directory, "skill.yaml", **override)
        with pytest.raises(SkillValidationError) as caught:
            load_skills(directory)
        assert expected in str(caught.value)
        assert "skill.yaml" in str(caught.value)

    duplicate_dir = tmp_path / "duplicate"
    duplicate_dir.mkdir()
    _write_skill(duplicate_dir, "a.yaml")
    _write_skill(duplicate_dir, "b.yaml")
    with pytest.raises(SkillValidationError, match="重复"):
        load_skills(duplicate_dir)

    broken_dir = tmp_path / "broken"
    broken_dir.mkdir()
    (broken_dir / "skill.yaml").write_text("id: [unclosed", encoding="utf-8")
    with pytest.raises(SkillValidationError, match="解析失败"):
        load_skills(broken_dir)

    with pytest.raises(SkillValidationError, match="目录不存在"):
        load_skills(tmp_path / "missing")


def test_builtin_templates_include_three_distinct_skills():
    """仓库内置三个采购示例 Skill，工具白名单与知识范围各不相同。"""
    registry = load_skills()
    assert [item.id for item in registry.skills] == [
        "procurement-policy",
        "purchase-request-assistant",
        "supplier-risk-analysis",
    ]
    by_id = {item.id: item for item in registry.skills}
    assert all(item.enabled and item.version == "1.0.0" for item in registry.skills)
    assert all(item.system_prompt.strip() for item in registry.skills)
    assert by_id["procurement-policy"].allowed_tools == ()
    assert "create_purchase_request_draft" in by_id["purchase-request-assistant"].allowed_tools
    assert "get_invoice_status" in by_id["supplier-risk-analysis"].allowed_tools
    assert "create_purchase_request_draft" not in by_id["supplier-risk-analysis"].allowed_tools
    assert by_id["procurement-policy"].knowledge_scope.categories != (
        by_id["purchase-request-assistant"].knowledge_scope.categories
    )
    assert by_id["supplier-risk-analysis"].knowledge_scope.departments
    assert (
        by_id["purchase-request-assistant"].prompt_label
        == "skill.purchase-request-assistant@1.0.0"
    )


def test_skill_list_api_filters_by_user_permissions():
    """匿名、申请人与审批员看到的技能范围逐级扩大，字段包含范围摘要。"""
    reset_skill_registry_cache()
    with TestClient(app) as client:
        original = _install_chat_env(client, _session_handler())
        try:
            anonymous = client.get("/api/ai/skills")
            assert anonymous.status_code == 200
            items = anonymous.json()["items"]
            assert [item["id"] for item in items] == ["procurement-policy"]
            first = items[0]
            assert {"id", "name", "description", "version", "allowed_tools",
                    "knowledge_scope", "knowledge_scope_summary", "enabled"} <= set(first)
            assert first["enabled"] is True
            assert first["knowledge_scope"]["categories"]

            applicant = client.get(
                "/api/ai/skills",
                headers={"Authorization": "Bearer applicant-token"},
            )
            assert [item["id"] for item in applicant.json()["items"]] == [
                "procurement-policy",
                "purchase-request-assistant",
            ]

            approver = client.get(
                "/api/ai/skills",
                headers={"Authorization": "Bearer approver-token"},
            )
            assert [item["id"] for item in approver.json()["items"]] == [
                "procurement-policy",
                "purchase-request-assistant",
                "supplier-risk-analysis",
            ]
        finally:
            _restore_chat_env(original)


def test_chat_without_skill_is_unchanged_and_with_skill_composes_prompt_and_tools(
    monkeypatch,
):
    """不选技能保持原提示词与工具；选择技能后组合提示词并记录版本。"""
    api_module = importlib.import_module("app.routers.api")
    observers: list[RunObserver] = []

    class CapturingObserver(RunObserver):
        """捕获路由创建的观测实例，验证 prompt_version 与元数据。"""

        def __init__(self, *args: Any, **kwargs: Any):
            super().__init__(*args, **kwargs)
            observers.append(self)

    monkeypatch.setattr(api_module, "RunObserver", CapturingObserver)
    captured: dict[str, Any] = {}
    skill = get_skill_registry().require("purchase-request-assistant")
    with TestClient(app) as client:
        original = _install_chat_env(client, _session_handler(captured))
        try:
            plain = client.post(
                "/api/ai/chat",
                headers={"Authorization": "Bearer applicant-token"},
                json={
                    "messages": [{"role": "user", "content": "查一下申请"}],
                    "use_knowledge_base": False,
                },
            )
            selected = client.post(
                "/api/ai/chat",
                headers={"Authorization": "Bearer applicant-token"},
                json={
                    "messages": [{"role": "user", "content": "查一下库存"}],
                    "use_knowledge_base": False,
                    "skill_id": "purchase-request-assistant",
                },
            )
        finally:
            _restore_chat_env(original)

    assert plain.status_code == 200 and selected.status_code == 200
    assert "event: skill" not in plain.text
    assert "event: skill" in selected.text
    assert '"id": "purchase-request-assistant"' in selected.text
    assert '"version": "1.0.0"' in selected.text

    plain_body, selected_body = captured["bodies"]
    plain_system = plain_body["messages"][0]["content"]
    selected_system = selected_body["messages"][0]["content"]
    assert "当前技能" not in plain_system
    assert "当前技能：采购申请助手" in selected_system
    assert "你是采购申请助手" in selected_system
    assert "不覆盖系统安全边界" in selected_system

    plain_tools = {item["function"]["name"] for item in plain_body.get("tools", [])}
    selected_tools = {item["function"]["name"] for item in selected_body.get("tools", [])}
    assert "get_purchase_request_status" in plain_tools
    assert "get_purchase_request_status" not in selected_tools
    assert selected_tools == {
        "get_inventory",
        "list_suppliers",
        "create_purchase_request_draft",
        "remember_user_memory",
        "request_human_handoff",
    }

    assert len(observers) == 2
    assert observers[0].prompt_version == prompt_version_for(None)
    assert "skill_id" not in observers[0].metadata
    assert observers[1].prompt_version == prompt_version_for(skill)
    assert observers[1].prompt_version.endswith("skill.purchase-request-assistant@1.0.0")
    assert observers[1].metadata["skill_id"] == "purchase-request-assistant"
    assert observers[1].metadata["skill_version"] == "1.0.0"
    assert observers[1].metadata["skill_name"] == "采购申请助手"


def test_chat_rejects_unknown_disabled_and_forbidden_skills(tmp_path):
    """未知技能 404、停用技能 403、权限不足 403，均给出可读中文说明。"""
    _write_skill(tmp_path, "disabled.yaml", id="disabled-skill", enabled=False)
    _write_skill(
        tmp_path,
        "public.yaml",
        id="public-skill",
        name="公共技能",
        allowed_tools=[],
        knowledge_scope={},
    )
    _write_skill(
        tmp_path,
        "approver-only.yaml",
        id="approver-only",
        name="审批专用技能",
        allowed_tools=["list_pending_approvals"],
        knowledge_scope={},
    )
    reset_skill_registry_cache()
    with TestClient(app) as client:
        original = _install_chat_env(
            client, skills_dir=str(tmp_path), agent_timeout_seconds=10
        )
        try:
            unknown = client.post(
                "/api/ai/chat",
                headers={"Authorization": "Bearer applicant-token"},
                json={
                    "messages": [{"role": "user", "content": "你好"}],
                    "skill_id": "missing-skill",
                },
            )
            assert unknown.status_code == 404
            assert "不存在" in unknown.json()["detail"]

            disabled = client.post(
                "/api/ai/chat",
                headers={"Authorization": "Bearer applicant-token"},
                json={
                    "messages": [{"role": "user", "content": "你好"}],
                    "skill_id": "disabled-skill",
                },
            )
            assert disabled.status_code == 403
            assert "已停用" in disabled.json()["detail"]

            listed = client.get("/api/ai/skills")
            assert [item["id"] for item in listed.json()["items"]] == ["public-skill"]

            forbidden = client.post(
                "/api/ai/chat",
                headers={"Authorization": "Bearer applicant-token"},
                json={
                    "messages": [{"role": "user", "content": "分析风险"}],
                    "skill_id": "approver-only",
                },
            )
            assert forbidden.status_code == 403
            assert "无权使用" in forbidden.json()["detail"]
        finally:
            _restore_chat_env(original)
            reset_skill_registry_cache()


def test_chat_rejects_skill_when_non_python_backend_is_selected():
    """n8n 分支不经过本服务 Skill 约束，选择技能时必须在流前明确拒绝。"""
    with TestClient(app) as client:
        original = _install_chat_env(
            client,
            agent_backend="n8n",
            n8n_webhook_url="http://n8n.test/webhook/procure-assistant",
            n8n_bridge_token=SecretStr("bridge-token"),
        )
        try:
            response = client.post(
                "/api/ai/chat",
                headers={"Authorization": "Bearer applicant-token"},
                json={
                    "messages": [{"role": "user", "content": "你好"}],
                    "skill_id": "procurement-policy",
                },
            )
        finally:
            _restore_chat_env(original)
    assert response.status_code == 422
    assert "不支持 Skill" in response.json()["detail"]


def test_runtime_skill_whitelist_blocks_out_of_scope_tool_and_audits():
    """执行层二次校验白名单，越权调用返回明确错误并写入拒绝审计。"""

    class FakeBusiness:
        """只读工具测试用业务替身。"""

        async def get(self, path: str, authorization: str, params: dict | None = None):
            """库存查询返回空列表，不访问真实接口。"""
            return {"items": []}

    runtime = ToolRuntime(
        build_registry(HANDLERS, 1.0),
        ConfirmationStore(60),
        pool=None,  # type: ignore[arg-type]
        receipts=ToolReceiptStore(),
        audits=ToolAuditStore(),
    )
    context = ToolContext(
        FakeBusiness(),  # type: ignore[arg-type]
        "Bearer " + "a" * 64,
        user_id="u-admin",
        role="admin",
        user_name="管理员",
        permissions=ALL_PERMISSIONS,
        allowed_tools=frozenset({"get_inventory"}),
        skill_id="supplier-risk-analysis",
        skill_version="1.0.0",
        skill_name="供应商风险分析",
    )

    async def exercise():
        """依次验证白名单外拒绝、白名单内放行与基础工具豁免。"""
        denied = await runtime.execute(
            "list_suppliers", {"keyword": "华北"}, context, "trace-skill-denied"
        )
        assert denied.result["error"]["code"] == "skill_tool_not_allowed"
        assert "供应商风险分析" in denied.result["error"]["message"]
        assert denied.status == "forbidden"
        audit = await runtime.audits.list(tool_name="list_suppliers")
        item = audit["items"][0]
        assert item["allowed"] is False
        assert item["deny_reason"] == "skill_tool_not_allowed"
        assert item["result"]["skill"]["id"] == "supplier-risk-analysis"
        assert item["result"]["skill"]["version"] == "1.0.0"

        allowed = await runtime.execute("get_inventory", {}, context, "trace-skill-allowed")
        assert allowed.result["ok"] is True

        handoff = await runtime.execute(
            "request_human_handoff",
            {"reason": "user_request", "summary": "需要人工确认"},
            context,
            "trace-skill-handoff",
        )
        assert handoff.result["ok"] is True

    asyncio.run(exercise())


def test_knowledge_scope_sql_ands_with_document_visibility_in_both_channels():
    """技能知识范围与 3B 可见范围在向量和词法召回中都按 AND 叠加。"""
    scope = KnowledgeScope(
        categories=("供应商管理",),
        departments=("采购部", "财务部"),
    )
    clause, params = knowledge_scope_sql("d", scope)
    assert "meta->>'category'" in clause
    assert "ANY(%s::text[])" in clause
    assert params == (["供应商管理"], ["采购部", "财务部"])

    rows = [
        {
            "document_id": "00000000-0000-0000-0000-000000000001",
            "filename": "供应商管理制度.md",
            "chunk_index": 0,
            "content": "供应商风险规则",
            "meta": {},
            "similarity": 0.8,
            "chunk_id": "chunk-1",
            "match": "vector",
        }
    ]
    connection = FakeConnection(
        lambda sql, params: FakeCursor(rows if "embedding" in sql else [])
    )
    access = AccessContext(user_id="u-1", role="buyer", department="采购部")
    asyncio.run(
        search_documents(
            FakePool(connection),
            HashEmbedding(8),
            "供应商风险",
            3,
            access=access,
            scope=scope,
        )
    )
    vector_sql, vector_params = connection.executed[0]
    lexical_sql, lexical_params = connection.executed[1]
    for sql in (vector_sql, lexical_sql):
        assert "visibility_scope = 'all'" in sql
        assert "d.visibility_departments && %s::text[]" in sql
        assert "COALESCE(d.meta->>'category', '') = ANY(%s::text[])" in sql
        assert "= ANY(%s::text[])" in sql
    # 参数顺序：查询/向量、提供方、权限三元组、技能类别与部门、查询向量/文本、限额。
    assert vector_params[2:5] == (False, ["buyer"], ["采购部"])
    assert vector_params[5:7] == (["供应商管理"], ["采购部", "财务部"])
    assert lexical_params[2:5] == (False, ["buyer"], ["采购部"])
    assert lexical_params[5:7] == (["供应商管理"], ["采购部", "财务部"])

    # 跨部门文档即使落入技能知识范围，仍被文档鉴权拒绝。
    finance_document = {
        "id": "00000000-0000-0000-0000-000000000002",
        "visibility_scope": "departments",
        "visibility_departments": ["财务部"],
        "department": "财务部",
        "meta": {"category": "供应商管理"},
    }
    assert scope.matches(finance_document) is True
    assert document_visibility_matches(finance_document, access) is False
    assert (
        document_visibility_matches(
            finance_document,
            AccessContext(user_id="u-2", role="buyer", department="财务部"),
        )
        is True
    )


def test_knowledge_scope_tags_document_ids_and_matches_semantics():
    """标签与文档 ID 条件正确生成，单文档判断遵循维度内 OR、维度间 AND。"""
    document_id = "00000000-0000-0000-0000-000000000010"
    scope = KnowledgeScope(
        tags=("制度", "合规"),
        document_ids=(document_id,),
        categories=("采购流程",),
    )
    clause, params = knowledge_scope_sql("d", scope)
    assert "jsonb_typeof(d.meta->'tags') = 'array'" in clause
    assert "d.id::text = ANY(%s::text[])" in clause
    assert "COALESCE(d.meta->>'category', '') = ANY(%s::text[])" in clause
    assert params == (
        ["采购流程"],
        ["制度", "合规"],
        ["制度", "合规"],
        [document_id],
    )

    matching = {
        "id": document_id,
        "meta": {"category": "采购流程", "tags": ["合规", "付款"]},
    }
    wrong_category = {
        "id": document_id,
        "meta": {"category": "供应商管理", "tags": ["合规"]},
    }
    missing_tag = {
        "id": document_id,
        "meta": {"category": "采购流程", "tags": ["付款"]},
    }
    wrong_document = {
        "id": "00000000-0000-0000-0000-000000000011",
        "meta": {"category": "采购流程", "tags": ["制度"]},
    }
    assert scope.matches(matching) is True
    assert scope.matches(wrong_category) is False
    assert scope.matches(missing_tag) is False
    assert scope.matches(wrong_document) is False
    assert scope.matches(
        {"id": document_id, "meta": {"category": "采购流程", "tags": "合规"}}
    ) is True


def test_chat_passes_skill_knowledge_scope_alongside_document_access(monkeypatch):
    """聊天按已选技能把知识范围与当前用户检索身份一起交给检索服务。"""
    api_module = importlib.import_module("app.routers.api")
    captured: dict[str, Any] = {}
    retrieved_scope: list[KnowledgeScope] = []

    async def fake_retrieve_sources(
        pool,
        provider,
        query,
        top_k,
        min_similarity,
        **kwargs,
    ):
        """记录技能范围与访问上下文，返回空命中避免访问数据库。"""
        captured["access"] = kwargs.get("access")
        captured["scope"] = kwargs.get("knowledge_scope")
        retrieved_scope.append(kwargs.get("knowledge_scope"))
        return [], []

    monkeypatch.setattr(api_module, "retrieve_sources", fake_retrieve_sources)
    skill = get_skill_registry().require("supplier-risk-analysis")
    with TestClient(app) as client:
        original = _install_chat_env(client, _session_handler())
        try:
            response = client.post(
                "/api/ai/chat",
                headers={"Authorization": "Bearer approver-token"},
                json={
                    "messages": [{"role": "user", "content": "分析供应商风险"}],
                    "skill_id": "supplier-risk-analysis",
                },
            )
        finally:
            _restore_chat_env(original)

    assert response.status_code == 200
    assert "event: skill" in response.text
    assert retrieved_scope == [skill.knowledge_scope]
    access = captured["access"]
    assert access.user_id == "u-approver"
    assert access.department == "财务部"
    assert captured["scope"].departments == ("采购部", "财务部", "质检部")


def test_stream_agent_records_skill_on_model_span_and_filters_tools():
    """直接调用 Agent 门面时，模型 span 记录技能版本且只暴露白名单工具。"""
    slot = get_skill_registry().require("purchase-request-assistant")
    captured: dict[str, Any] = {}
    observer = RunObserver(
        "run-skill-span",
        prompt_version=prompt_version_for(slot),
    )

    async def exercise():
        """跑一轮真实模型分支并检查 span 与工具列表。"""
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_session_handler(captured))
        ) as client:
            settings = Settings(
                llm_api_key=SecretStr("test-key"), agent_timeout_seconds=5
            )
            async for _ in stream_agent(
                settings,
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(60),
                [ChatMessage(role="user", content="库存还有多少")],
                [],
                "Bearer applicant-token",
                user=APPLICANT_SESSION,
                observer=observer,
                skill=slot,
            ):
                pass

    asyncio.run(exercise())
    tools = {item["function"]["name"] for item in captured["bodies"][0]["tools"]}
    assert tools == {
        "get_inventory",
        "list_suppliers",
        "create_purchase_request_draft",
        "remember_user_memory",
        "request_human_handoff",
    }
    model_span = next(span for span in observer.spans if span["span_kind"] == "model")
    assert model_span["prompt_version"] == prompt_version_for(slot)
    assert model_span["attributes"]["skill_id"] == "purchase-request-assistant"
    assert model_span["attributes"]["skill_version"] == "1.0.0"


def test_build_messages_appends_skill_prompt_and_keeps_existing_sections():
    """技能提示词追加在基础提示词之后，记忆与知识片段位置保持兼容。"""
    slot = get_skill_registry().require("procurement-policy")
    messages = [ChatMessage(role="user", content="驳回后能否重提")]
    plain = build_messages(messages, [], skill=None)
    enriched = build_messages(
        messages,
        [],
        memories=[{"kind_label": "偏好", "content": "回答简洁"}],
        skill=slot,
    )
    assert plain[0]["content"] == build_messages(messages, [])[0]["content"]
    content = enriched[0]["content"]
    assert "当前技能：采购制度问答（procurement-policy@1.0.0）" in content
    assert "你是采购制度问答助手" in content
    assert "用户长期记忆" in content
    assert content.index("当前技能") < content.index("用户长期记忆")


def test_retrieve_sources_forwards_scope_only_when_skill_selected(monkeypatch):
    """未选技能时沿用旧检索调用，选了技能才把范围传给召回层。"""
    captured: list[Any] = []

    async def fake_search(pool, provider, query, top_k, access=None, scope=None):
        """记录检索参数并返回空命中。"""
        captured.append({"access": access, "scope": scope})
        return {"embedding_provider": provider.identity, "hits": []}

    monkeypatch.setattr("app.services.rag.search_documents", fake_search)
    scope = KnowledgeScope(categories=("采购流程",))
    access = AccessContext(user_id="u-1", role="buyer", department="采购部")

    asyncio.run(
        retrieve_sources(
            FakePool(FakeConnection()),
            HashEmbedding(8),
            "采购流程",
            3,
            0.1,
            access=access,
        )
    )
    assert captured[0] == {"access": access, "scope": None}
    captured.clear()
    asyncio.run(
        retrieve_sources(
            FakePool(FakeConnection()),
            HashEmbedding(8),
            "采购流程",
            3,
            0.1,
            access=access,
            knowledge_scope=scope,
        )
    )
    assert captured[0] == {"access": access, "scope": scope}
