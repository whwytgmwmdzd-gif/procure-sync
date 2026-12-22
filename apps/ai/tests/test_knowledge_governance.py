"""知识库治理单元测试：生命周期、版本审计、重建索引幂等与文档级检索权限。"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import knowledge
from app.services.business_api import BusinessAPI
from app.services.documents import search_documents
from app.services.embedding import HashEmbedding
from app.services.knowledge_access import (
    AccessContext,
    access_context_for_user,
    can_manage_knowledge,
    can_view_knowledge,
    document_visibility_matches,
    normalize_visibility,
    visibility_sql,
)
from app.services.rag import retrieve_sources
from app.tools.permissions import KNOWLEDGE_MANAGE, KNOWLEDGE_VIEW, permissions_for_user


class FakeCursor:
    """按顺序返回预设结果，记录执行过的 SQL 与参数。"""

    def __init__(self, rows: list[dict] | None = None):
        """保存游标可读取的模拟行。"""
        self.rows = rows or []

    async def fetchone(self):
        """返回首行模拟数据。"""
        return self.rows[0] if self.rows else None

    async def fetchall(self):
        """返回全部模拟行。"""
        return list(self.rows)


class FakeConnection:
    """最小数据库连接替身，支持事务、查询记录和按 SQL 返回游标。"""

    def __init__(self, handler=None):
        """保存自定义执行逻辑并初始化记录列表。"""
        self.handler = handler
        self.executed: list[tuple[str, tuple]] = []

    async def execute(self, sql: str, params: tuple | None = None):
        """记录 SQL，并按需交给测试用例预设的处理器。"""
        self.executed.append((sql, tuple(params or ())))
        if self.handler is not None:
            result = self.handler(sql, params)
            if hasattr(result, "__await__"):
                return await result
            return result
        return FakeCursor()

    @asynccontextmanager
    async def transaction(self):
        """提供异步事务上下文，不真正提交数据库。"""
        yield self


class FakePool:
    """模拟异步连接池，让服务层事务逻辑在无数据库环境下执行。"""

    def __init__(self, connection: FakeConnection):
        """保存共享的模拟连接。"""
        self.current = connection

    @asynccontextmanager
    async def connection(self):
        """每次借用连接都返回同一个测试替身。"""
        yield self.current


class CaptureProvider(HashEmbedding):
    """固定维度哈希向量提供方，用于验证是否需要重新嵌入。"""

    def __init__(self, calls: list[list[str]] | None = None):
        """初始化身份与调用记录。"""
        super().__init__(dimension=8)
        self.calls = calls if calls is not None else []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """记录嵌入调用，便于断言幂等路径未触发重嵌入。"""
        self.calls.append(list(texts))
        return await super().embed(texts)


def test_document_state_machine_allows_only_legal_transitions():
    """状态机覆盖提交、通过、驳回、发布、编辑、归档及非法跳转。"""
    assert knowledge.validate_transition("draft", "submit") == "pending_review"
    assert knowledge.validate_transition("pending_review", "approve") == "pending_review"
    assert knowledge.validate_transition("pending_review", "reject") == "draft"
    assert (
        knowledge.validate_transition(
            "pending_review", "publish", review_decision="approved"
        )
        == "published"
    )
    assert knowledge.validate_transition("published", "edit") == "draft"
    assert knowledge.validate_transition("published", "archive") == "archived"
    assert knowledge.validate_transition("expired", "rollback") == "published"

    with pytest.raises(ValueError, match="尚未审核通过"):
        knowledge.validate_transition("pending_review", "publish")
    with pytest.raises(ValueError, match="尚未审核通过"):
        knowledge.validate_transition(
            "pending_review", "publish", review_decision="rejected"
        )
    with pytest.raises(ValueError, match="只有草稿"):
        knowledge.validate_transition("published", "submit")
    with pytest.raises(ValueError, match="只有待审"):
        knowledge.validate_transition("draft", "approve")
    with pytest.raises(ValueError, match="只有待审"):
        knowledge.validate_transition("published", "publish", review_decision="approved")
    with pytest.raises(ValueError, match="已经归档"):
        knowledge.validate_transition("archived", "archive")
    with pytest.raises(ValueError, match="只有草稿或已发布"):
        knowledge.validate_transition("expired", "edit")
    with pytest.raises(ValueError, match="不支持"):
        knowledge.validate_transition("draft", "delete")


def test_document_visibility_and_expiry_rules():
    """全员、角色、部门范围与过期推导遵循同一访问语义。"""
    now = datetime.now(timezone.utc)
    applicant = AccessContext(user_id="u-1", role="user", department="采购部")
    admin = AccessContext(user_id="u-2", role="admin", is_admin=True)
    guest = AccessContext()

    all_document = {"visibility_scope": "all"}
    role_document = {
        "visibility_scope": "roles",
        "visibility_roles": ["approver", "knowledge-admin"],
    }
    department_document = {
        "visibility_scope": "departments",
        "visibility_departments": ["采购部"],
    }

    assert document_visibility_matches(all_document, guest)
    assert document_visibility_matches(role_document, admin)
    assert not document_visibility_matches(role_document, applicant)
    assert document_visibility_matches(department_document, applicant)
    assert not document_visibility_matches(department_document, guest)

    assert (
        knowledge.effective_document_status(
            {"status": "published", "expires_at": now - timedelta(minutes=1)}
        )
        == "expired"
    )
    assert (
        knowledge.effective_document_status(
            {"status": "published", "expires_at": now + timedelta(minutes=1)}
        )
        == "published"
    )
    assert knowledge.effective_document_status({"status": "draft"}) == "draft"
    assert normalize_visibility("roles", [" approver ", "approver"], []) == (
        "roles",
        ["approver"],
        [],
    )
    with pytest.raises(ValueError, match="至少选择"):
        normalize_visibility("departments", [], [])


def test_knowledge_permissions_mapping_and_role_checks():
    """知识库查看与管理权限沿用 Nest 权限编码，管理员始终全量放行。"""
    view_user = {
        "id": "u-view",
        "role": "knowledge-admin",
        "permissions": [KNOWLEDGE_VIEW],
    }
    manage_user = {
        "id": "u-manage",
        "role": "knowledge-admin",
        "permissions": [KNOWLEDGE_MANAGE],
    }
    ordinary_user = {"id": "u-user", "role": "user", "permissions": ["orders:view"]}
    admin_user = {"id": "u-admin", "role": "admin", "permissions": []}

    assert permissions_for_user(view_user) == frozenset({KNOWLEDGE_VIEW})
    assert can_view_knowledge(view_user)
    assert not can_manage_knowledge(view_user)
    assert can_manage_knowledge(manage_user)
    # 只授予管理按钮时也应能进入管理页读取列表，避免页面和接口权限口径分裂。
    assert can_view_knowledge(manage_user)
    assert not can_view_knowledge(ordinary_user)
    assert can_manage_knowledge(admin_user)
    assert access_context_for_user(manage_user).is_admin
    assert access_context_for_user(ordinary_user).is_admin is False
    assert not can_view_knowledge(None)


def test_search_sql_filters_status_time_and_visibility_in_both_channels():
    """向量与词法 SQL 都在数据库召回阶段约束发布状态、时间窗和可见范围。"""
    rows = [
        {
            "document_id": "00000000-0000-0000-0000-000000000001",
            "filename": "采购部制度.md",
            "chunk_index": 0,
            "content": "采购部内部制度",
            "meta": {},
            "similarity": 0.82,
            "chunk_id": "chunk-1",
            "match": "vector",
        }
    ]
    connection = FakeConnection(lambda sql, params: FakeCursor(rows if "embedding" in sql else []))
    pool = FakePool(connection)
    provider = CaptureProvider()
    access = AccessContext(user_id="u-1", role="user", department="采购部")

    result = asyncio.run(
        search_documents(pool, provider, "采购流程", 3, access=access)
    )

    assert [hit["filename"] for hit in result["hits"]] == ["采购部制度.md"]
    vector_sql, vector_params = connection.executed[0]
    lexical_sql, lexical_params = connection.executed[1]
    for sql in (vector_sql, lexical_sql):
        assert "d.status = 'published'" in sql
        assert "d.effective_from IS NULL OR d.effective_from <= now()" in sql
        assert "d.expires_at IS NULL OR d.expires_at > now()" in sql
        assert "d.visibility_scope = 'all'" in sql
        assert "d.visibility_roles && %s::text[]" in sql
        assert "d.visibility_departments && %s::text[]" in sql
    # 参数顺序：向量的查询向量、提供方、管理员标记、角色列表、部门列表、排序向量和限额。
    assert vector_params[2:5] == (False, ["user"], ["采购部"])
    assert lexical_params[2:5] == (False, ["user"], ["采购部"])

    clause, params = visibility_sql("d", access)
    assert "visibility_scope = 'all'" in clause
    assert params == (False, ["user"], ["采购部"])


def test_retrieve_sources_passes_access_and_never_emits_restricted_sources(monkeypatch):
    """sources 只从已按当前身份过滤的命中生成，受限文档不会出现在引用中。"""
    restricted = {
        "document_id": "restricted",
        "filename": "仅财务部可见.md",
        "chunk_index": 0,
        "content": "财务内部流程",
        "meta": {},
        "similarity": 0.95,
        "visibility_scope": "departments",
        "visibility_departments": ["财务部"],
    }
    public = {
        "document_id": "public",
        "filename": "全员制度.md",
        "chunk_index": 1,
        "content": "全员采购制度",
        "meta": {},
        "similarity": 0.8,
        "visibility_scope": "all",
    }
    captured_access: list[AccessContext | None] = []

    async def fake_search(pool, provider, query, top_k, access=None):
        """模拟数据库召回：只返回当前身份可见的片段，同时记录服务层透传的身份。"""
        captured_access.append(access)
        visible = [
            hit
            for hit in (restricted, public)
            if document_visibility_matches(hit, access)
        ]
        return {"embedding_provider": provider.identity, "hits": visible[:top_k]}

    monkeypatch.setattr("app.services.rag.search_documents", fake_search)
    access = AccessContext(user_id="u-1", role="user", department="采购部")
    hits, sources = asyncio.run(
        retrieve_sources(
            FakePool(FakeConnection()),
            CaptureProvider(),
            "采购流程",
            3,
            0.1,
            access=access,
        )
    )

    assert captured_access == [access]
    assert [hit["filename"] for hit in hits] == ["全员制度.md"]
    assert sources == [
        {
            "filename": "全员制度.md",
            "chunk_index": 1,
            "similarity": 0.8,
            "kind": "knowledge",
            "match": "vector",
        }
    ]


def test_knowledge_api_enforces_view_and_manage_permissions(monkeypatch):
    """知识库 API 要求登录会话；只读权限不能新建，管理权限才能写入。"""
    current_user = {"id": "u-1", "displayName": "测试用户", "role": "user", "permissions": []}

    async def fake_session(self, authorization):
        """按测试用例切换当前登录用户权限。"""
        return current_user

    async def fake_list(pool, **kwargs):
        """返回固定分页结构，隔离数据库调用。"""
        return {
            "items": [],
            "total": 0,
            "page": 1,
            "page_size": 20,
            "departments": [],
        }

    async def fake_create(*args, **kwargs):
        """返回固定详情结构，供接口返回 201。"""
        return {"id": "00000000-0000-0000-0000-000000000001", "filename": kwargs["filename"]}

    monkeypatch.setattr(BusinessAPI, "session", fake_session)
    monkeypatch.setattr("app.routers.api.list_documents", fake_list)
    monkeypatch.setattr("app.routers.api.create_document", fake_create)
    monkeypatch.setattr(
        "app.routers.api.create_embedding",
        lambda settings, client: CaptureProvider(),
    )

    with TestClient(app) as client:
        assert client.get("/api/ai/knowledge/documents").status_code == 401
        assert (
            client.get(
                "/api/ai/knowledge/documents",
                headers={"Authorization": "Bearer test"},
            ).status_code
            == 403
        )

        current_user = {
            "id": "u-view",
            "displayName": "只读管理员",
            "role": "knowledge-admin",
            "permissions": [KNOWLEDGE_VIEW],
        }
        headers = {"Authorization": "Bearer test"}
        assert client.get("/api/ai/knowledge/documents", headers=headers).status_code == 200
        assert (
            client.post(
                "/api/ai/knowledge/documents",
                headers=headers,
                json={"filename": "制度.md", "content": "采购制度正文"},
            ).status_code
            == 403
        )

        current_user = {
            "id": "u-manage",
            "displayName": "知识库管理员",
            "role": "knowledge-admin",
            "permissions": [KNOWLEDGE_VIEW, KNOWLEDGE_MANAGE],
        }
        response = client.post(
            "/api/ai/knowledge/documents",
            headers=headers,
            json={"filename": "制度.md", "content": "采购制度正文"},
        )
        assert response.status_code == 201
        assert response.json()["filename"] == "制度.md"


def test_publish_version_records_reviewer_and_publication_time(monkeypatch):
    """发布动作生成新快照，并保留审核人、审核时间与发布审计。"""
    document_id = uuid4()
    current_version_id = uuid4()
    new_version_id = uuid4()
    reviewed_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    connection = FakeConnection()
    pool = FakePool(connection)
    row = {
        "id": document_id,
        "filename": "采购制度.md",
        "content_type": "text/markdown",
        "content": "采购制度正文",
        "chunk_size": 100,
        "overlap": 20,
        "embedding_provider": "hash-v1",
        "status": "pending_review",
        "review_decision": "approved",
        "reviewed_by": "审核员甲",
        "reviewed_at": reviewed_at,
        "published_by": "",
        "published_at": None,
        "current_version_no": 2,
        "current_version_id": current_version_id,
        "version_meta": {"visibility_scope": "all"},
        "reindex_signature": "sig-2",
        "expires_at": None,
        "updated_at": reviewed_at,
        "created_at": reviewed_at,
    }
    inserted: dict = {}

    async def fake_fetch(connection, target_id):
        """返回待发布文档的锁定快照。"""
        assert target_id == document_id
        return row

    async def fake_insert(connection, **kwargs):
        """记录发布版本参数并返回固定版本 ID。"""
        inserted.update(kwargs)
        return new_version_id

    async def fake_copy(connection, source_id, target_id, *, live_document_id=None):
        """校验发布快照的复制来源与当前生效切块目标。"""
        inserted["copy_args"] = (source_id, target_id, live_document_id)

    async def fake_event(connection, **kwargs):
        """记录发布审计事件。"""
        inserted["event"] = kwargs

    async def fake_detail(pool, document_id):
        """返回可识别的发布结果。"""
        return {"id": str(document_id), "status": "published"}

    monkeypatch.setattr(knowledge, "_fetch_locked_document", fake_fetch)
    monkeypatch.setattr(knowledge, "_insert_version", fake_insert)
    monkeypatch.setattr(knowledge, "_copy_version_chunks", fake_copy)
    monkeypatch.setattr(knowledge, "_record_event", fake_event)
    monkeypatch.setattr(knowledge, "get_document_detail", fake_detail)

    result = asyncio.run(
        knowledge.publish_document(
            pool,
            str(document_id),
            actor={"id": "publisher-1", "name": "发布员乙", "role": "knowledge-admin"},
        )
    )

    assert result["status"] == "published"
    assert inserted["version_no"] == 3
    assert inserted["action"] == "publish"
    assert inserted["source_version_id"] == current_version_id
    assert inserted["reviewed_by"] == "审核员甲"
    assert inserted["reviewed_at"] == reviewed_at
    assert inserted["published_by"] == "发布员乙"
    assert inserted["published_at"] is not None
    assert inserted["audit"]["actor_id"] == "publisher-1"
    assert inserted["copy_args"] == (current_version_id, new_version_id, document_id)
    assert inserted["event"]["action"] == "published"
    assert inserted["event"]["to_status"] == "published"
    update_sql, update_params = next(
        item for item in connection.executed if "UPDATE ai.documents SET" in item[0]
    )
    assert "status = 'published'" in update_sql
    assert update_params[:3] == (3, "发布员乙", inserted["published_at"])


def test_reject_review_returns_document_to_draft_and_records_comment(monkeypatch):
    """审核驳回把待审文档退回草稿，并将审核意见保留在审计事件中。"""
    document_id = uuid4()
    current_version_id = uuid4()
    connection = FakeConnection()
    pool = FakePool(connection)
    row = {
        "id": document_id,
        "status": "pending_review",
        "expires_at": None,
        "current_version_no": 2,
        "current_version_id": current_version_id,
        "updated_at": datetime.now(timezone.utc),
        "created_at": datetime.now(timezone.utc),
    }
    recorded: dict = {}

    async def fake_fetch(connection, target_id):
        """返回待审文档。"""
        assert target_id == document_id
        return row

    async def fake_event(connection, **kwargs):
        """记录驳回事件与审核意见。"""
        recorded.update(kwargs)

    async def fake_detail(pool, target_id):
        """返回驳回后的草稿摘要。"""
        return {"id": str(document_id), "status": "draft", "review_decision": "rejected"}

    monkeypatch.setattr(knowledge, "_fetch_locked_document", fake_fetch)
    monkeypatch.setattr(knowledge, "_record_event", fake_event)
    monkeypatch.setattr(knowledge, "get_document_detail", fake_detail)

    result = asyncio.run(
        knowledge.review_document(
            pool,
            str(document_id),
            decision="rejected",
            comment="制度条款与现行流程不一致",
            actor={"id": "reviewer-1", "name": "审核员", "role": "knowledge-admin"},
        )
    )

    assert result["status"] == "draft"
    update_sql, update_params = next(
        item for item in connection.executed if "UPDATE ai.documents SET" in item[0]
    )
    assert "status = %s" in update_sql
    assert update_params[:3] == ("draft", "rejected", "审核员")
    assert recorded["action"] == "rejected"
    assert recorded["to_status"] == "draft"
    assert recorded["detail"] == {"comment": "制度条款与现行流程不一致"}


def test_rollback_creates_new_version_without_deleting_history(monkeypatch):
    """回滚恢复目标版本内容与元数据，但新增带审计的版本而不是改写旧版本。"""
    document_id = uuid4()
    current_version_id = uuid4()
    target_version_id = uuid4()
    new_version_id = uuid4()
    target_version = {
        "id": target_version_id,
        "version_no": 1,
        "filename": "采购制度-旧版.md",
        "content_type": "text/markdown",
        "content": "旧版采购制度",
        "chunk_size": 120,
        "overlap": 10,
        "embedding_provider": "hash-v1",
        "meta": {
            "department": "采购部",
            "visibility_scope": "departments",
            "visibility_departments": ["采购部"],
            "effective_from": "2026-01-01T00:00:00+00:00",
            "expires_at": "",
        },
        "action": "publish",
        "reindex_signature": "sig-1",
    }
    row = {
        "id": document_id,
        "filename": "采购制度-新版.md",
        "content_type": "text/markdown",
        "content": "新版采购制度",
        "chunk_size": 100,
        "overlap": 20,
        "embedding_provider": "hash-v1",
        "status": "published",
        "review_decision": "approved",
        "department": "",
        "current_version_no": 4,
        "current_version_id": current_version_id,
        "expires_at": None,
        "updated_at": datetime.now(timezone.utc),
        "created_at": datetime.now(timezone.utc),
    }

    def handler(sql, params):
        """目标版本查询返回历史快照，其他写语句返回空游标。"""
        if "FROM ai.document_versions" in sql:
            return FakeCursor([target_version])
        return FakeCursor()

    connection = FakeConnection(handler)
    pool = FakePool(connection)
    inserted: dict = {}

    async def fake_fetch(connection, target_id):
        """返回当前最新版本行。"""
        assert target_id == document_id
        return row

    async def fake_insert(connection, **kwargs):
        """记录回滚新版本参数。"""
        inserted.update(kwargs)
        return new_version_id

    async def fake_copy(connection, source_id, target_id, *, live_document_id=None):
        """记录从目标历史版本复制切块的动作。"""
        inserted["copy_args"] = (source_id, target_id, live_document_id)

    async def fake_event(connection, **kwargs):
        """记录回滚审计事件。"""
        inserted["event"] = kwargs

    async def fake_detail(pool, document_id):
        """返回可识别的回滚结果。"""
        return {"id": str(document_id), "status": "published", "current_version_no": 5}

    monkeypatch.setattr(knowledge, "_fetch_locked_document", fake_fetch)
    monkeypatch.setattr(knowledge, "_insert_version", fake_insert)
    monkeypatch.setattr(knowledge, "_copy_version_chunks", fake_copy)
    monkeypatch.setattr(knowledge, "_record_event", fake_event)
    monkeypatch.setattr(knowledge, "get_document_detail", fake_detail)

    result = asyncio.run(
        knowledge.rollback_document(
            pool,
            str(document_id),
            version_no=1,
            reason="恢复采购部旧制度",
            actor={"id": "admin-1", "name": "系统管理员", "role": "admin"},
        )
    )

    assert result["current_version_no"] == 5
    assert inserted["version_no"] == 5
    assert inserted["action"] == "rollback"
    assert inserted["lifecycle_status"] == "published"
    assert inserted["source_version_id"] == target_version_id
    assert inserted["content"] == "旧版采购制度"
    assert inserted["filename"] == "采购制度-旧版.md"
    assert inserted["meta"]["visibility_scope"] == "departments"
    assert inserted["meta"]["visibility_departments"] == ["采购部"]
    assert inserted["meta"]["department"] == "采购部"
    assert inserted["audit"]["target_version_no"] == 1
    assert inserted["audit"]["reason"] == "恢复采购部旧制度"
    assert inserted["copy_args"] == (target_version_id, new_version_id, document_id)
    assert inserted["event"]["from_status"] == "published"
    assert inserted["event"]["to_status"] == "published"
    assert inserted["event"]["detail"] == {
        "target_version_no": 1,
        "reason": "恢复采购部旧制度",
    }

    update_sql, update_params = next(
        item for item in connection.executed if "UPDATE ai.documents SET" in item[0]
    )
    assert "status = 'published'" in update_sql
    assert update_params[0] == "采购制度-旧版.md"
    assert update_params[10] == 5
    assert not any(
        sql.startswith("DELETE FROM ai.document_versions")
        for sql, _ in connection.executed
    )


def test_reindex_is_idempotent_for_same_content_chunking_and_provider(monkeypatch):
    """相同内容、切块参数与向量空间再次触发重建时只返回原版本且不调用嵌入模型。"""
    document_id = uuid4()
    version_id = uuid4()
    content = "采购申请审批后进入询价流程，所有变更都保留版本记录。"
    chunks = knowledge._split_with_limit(content, 60, 10)
    provider = CaptureProvider(calls=[])
    signature = knowledge.reindex_signature(
        content, 60, 10, provider.identity, provider.dimension
    )
    row = {
        "id": document_id,
        "filename": "采购制度.md",
        "content_type": "text/markdown",
        "embedding_provider": provider.identity,
        "content": content,
        "chunk_size": 60,
        "overlap": 10,
        "status": "published",
        "current_version_no": 2,
        "current_version_id": version_id,
        "version_meta": {},
        "reindex_signature": signature,
        "chunk_count": len(chunks),
        "expires_at": None,
    }

    def handler(sql, params):
        """版本快照切块计数查询返回当前切片数。"""
        if "FROM ai.document_version_chunks" in sql:
            return FakeCursor([{"total": len(chunks)}])
        return FakeCursor()

    connection = FakeConnection(handler)
    pool = FakePool(connection)

    async def fake_fetch(connection, target_id):
        """返回当前版本与已有重建指纹。"""
        assert target_id == document_id
        return row

    async def must_not_insert(*args, **kwargs):
        """幂等分支不应创建新版本。"""
        raise AssertionError("幂等重建不应写入新版本")

    monkeypatch.setattr(knowledge, "_fetch_locked_document", fake_fetch)
    monkeypatch.setattr(knowledge, "_insert_version", must_not_insert)

    result = asyncio.run(
        knowledge.reindex_document(
            pool,
            provider,
            str(document_id),
            actor={"id": "admin-1", "name": "系统管理员", "role": "admin"},
            embedding_dim=8,
        )
    )

    assert result["reindexed"] is False
    assert result["version_no"] == 2
    assert result["chunk_count"] == len(chunks)
    assert provider.calls == []
    assert not any("UPDATE ai.documents SET" in sql for sql, _ in connection.executed)


def test_reindex_creates_version_when_provider_or_chunking_changes(monkeypatch):
    """向量空间或切块参数变化时才重新嵌入并追加版本。"""
    document_id = uuid4()
    version_id = uuid4()
    new_version_id = uuid4()
    content = "采购申请审批后进入询价流程，所有变更都保留版本记录。"
    provider = CaptureProvider(calls=[])
    row = {
        "id": document_id,
        "filename": "采购制度.md",
        "content_type": "text/markdown",
        "embedding_provider": "old-provider",
        "content": content,
        "chunk_size": 80,
        "overlap": 10,
        "status": "published",
        "review_decision": "approved",
        "visibility_scope": "all",
        "visibility_roles": [],
        "visibility_departments": [],
        "department": "",
        "effective_from": None,
        "expires_at": None,
        "published_by": "发布员",
        "published_at": datetime.now(timezone.utc),
        "reviewed_by": "审核员",
        "reviewed_at": datetime.now(timezone.utc),
        "current_version_no": 1,
        "current_version_id": version_id,
        "version_meta": {},
        "reindex_signature": "old-signature",
        "chunk_count": 1,
    }

    def handler(sql, params):
        """当前版本切块数量查询返回旧快照数量。"""
        if "FROM ai.document_version_chunks" in sql:
            return FakeCursor([{"total": 1}])
        return FakeCursor()

    connection = FakeConnection(handler)
    pool = FakePool(connection)
    inserted: dict = {}

    async def fake_fetch(connection, target_id):
        """返回需要重建索引的旧版本。"""
        assert target_id == document_id
        return row

    async def fake_insert(connection, **kwargs):
        """记录新生成的重建索引版本参数。"""
        inserted.update(kwargs)
        return new_version_id

    async def fake_snapshot(connection, target_id, chunks, vectors):
        """验证重建后切块与向量数量一致。"""
        inserted["snapshot"] = (target_id, len(chunks), len(vectors))

    async def fake_live(connection, document_id, chunks, vectors):
        """验证当前检索切块已按新参数同步更新。"""
        inserted["live"] = (document_id, len(chunks), len(vectors))

    async def fake_event(connection, **kwargs):
        """记录重建索引审计事件。"""
        inserted["event"] = kwargs

    monkeypatch.setattr(knowledge, "_fetch_locked_document", fake_fetch)
    monkeypatch.setattr(knowledge, "_insert_version", fake_insert)
    monkeypatch.setattr(knowledge, "_insert_snapshot_chunks", fake_snapshot)
    monkeypatch.setattr(knowledge, "_replace_live_chunks", fake_live)
    monkeypatch.setattr(knowledge, "_record_event", fake_event)

    result = asyncio.run(
        knowledge.reindex_document(
            pool,
            provider,
            str(document_id),
            actor={"id": "admin-1", "name": "系统管理员", "role": "admin"},
            chunk_size=60,
            overlap=10,
            embedding_dim=8,
        )
    )

    assert result["reindexed"] is True
    assert result["version_no"] == 2
    assert provider.calls
    assert inserted["version_no"] == 2
    assert inserted["action"] == "reindex"
    assert inserted["source_version_id"] == version_id
    assert inserted["embedding_provider"] == provider.identity
    assert inserted["snapshot"][0] == new_version_id
    assert inserted["snapshot"][1:] == (inserted["live"][1], inserted["live"][2])
    assert inserted["event"]["action"] == "reindexed"
    update_sql, update_params = next(
        item for item in connection.executed if "UPDATE ai.documents SET" in item[0]
    )
    assert "embedding_provider = %s" in update_sql
    assert update_params[0] == provider.identity
    assert update_params[2] == 2
