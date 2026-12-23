"""运行观测、反馈与 Bad Case 导出：采集回退、聚合、权限与幂等。"""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import app
from app.schemas.api import ChatMessage
from app.services.agent import stream_agent
from app.services.business_api import BusinessAPI
from app.services.confirmations import ConfirmationStore
from app.services.observability import (
    ObservabilityStore,
    RunObserver,
    aggregate_metrics,
    build_bad_case_export_yaml,
    classify_run_outcome,
    persist_observer,
)

# 测试文件位置固定，避免从仓库根目录或 apps/ai 启动时读取错基准集。
AI_ROOT = Path(__file__).resolve().parents[1]


class FakeCursor:
    """按顺序返回固定行，模拟 psycopg 游标的 fetchone/fetchall。"""

    def __init__(self, rows: list[dict[str, Any]] | None = None):
        """保存本次查询应返回的行。"""
        self.rows = list(rows or [])

    async def fetchone(self) -> dict[str, Any] | None:
        """返回第一行或 None。"""
        return self.rows[0] if self.rows else None

    async def fetchall(self) -> list[dict[str, Any]]:
        """返回全部固定行。"""
        return self.rows


class FakeConnection:
    """记录 SQL 调用并按关键字返回夹具，避免单元测试连接 PostgreSQL。"""

    def __init__(self, handler):
        """handler 接收 SQL 与参数并返回固定行。"""
        self.handler = handler
        self.calls: list[tuple[str, Any]] = []

    async def execute(self, sql: str, params: Any = None) -> FakeCursor:
        """记录语句并交给夹具回调生成结果。"""
        self.calls.append((sql, params))
        return FakeCursor(self.handler(sql, params))


class FakePool:
    """最小异步连接池，每次上下文进入返回同一个记录对象。"""

    def __init__(self, handler):
        """保存 SQL 结果回调，测试结束后可直接断言调用参数。"""
        self.connection_object = FakeConnection(handler)

    @asynccontextmanager
    async def connection(self):
        """让生产代码中的 async with pool.connection() 原样运行。"""
        yield self.connection_object


class BrokenPool:
    """模拟观测数据库不可用，用于验证采集失败不影响聊天主流程。"""

    @asynccontextmanager
    async def connection(self):
        """连接建立阶段直接失败。"""
        raise RuntimeError("observability database offline")
        yield  # pragma: no cover


def make_settings(**overrides: Any) -> Settings:
    """构造不访问真实数据库与模型的测试配置。"""
    values: dict[str, Any] = {
        "llm_api_key": SecretStr("test-key"),
        "llm_model": "test-model",
        "agent_timeout_seconds": 5,
        "tool_timeout_seconds": 1,
    }
    values.update(overrides)
    return Settings(**values)


def test_model_span_records_ttft_tokens_and_node_spans():
    """真实模型路径记录 TTFT、输入输出 token，LangGraph 节点包装不改变回答。"""
    run_id = str(uuid4())
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        """第一次请求返回内容 token 和 usage，供观测断言。"""
        calls["count"] += 1
        return httpx.Response(
            200,
            text=(
                'data: {"choices":[{"delta":{"content":"库存正常"}}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":4,'
                '"total_tokens":16}}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    async def exercise():
        """通过正式 Agent 门面运行并注入运行采集器。"""
        observer = RunObserver(
            run_id,
            thread_id="user:u1:thread-1",
            user_id="u1",
            title="查库存",
            prompt_version="procure.assistant.system@1.1",
            metadata={"question": "查库存"},
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            events = []
            async for item in stream_agent(
                make_settings(),
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(300),
                [ChatMessage(role="user", content="查库存")],
                [],
                "",
                observer=observer,
            ):
                events.append(item)
        return events, observer

    events, observer = asyncio.run(exercise())
    assert calls["count"] == 1
    assert any(name == "token" for name, _ in events)
    node_names = {
        span["name"] for span in observer.spans if span["span_kind"] == "node"
    }
    assert {"prepare", "decide", "finalize"}.issubset(node_names)
    model_spans = [span for span in observer.spans if span["span_kind"] == "model"]
    assert len(model_spans) == 1
    span = model_spans[0]
    assert span["model_name"] == "test-model"
    assert span["prompt_version"] == "procure.assistant.system@1.1"
    assert span["input_tokens"] == 12
    assert span["output_tokens"] == 4
    assert span["total_tokens"] == 16
    assert span["ttft_ms"] is not None and span["ttft_ms"] >= 0
    assert span["status"] == "ok"


def test_model_error_records_span_and_chat_remains_readable():
    """模型上游失败记录错误 span，但聊天仍返回稳定错误事件而非抛异常。"""
    observer = RunObserver(str(uuid4()), prompt_version="prompt@1")

    def handler(request: httpx.Request) -> httpx.Response:
        """模拟模型网关 500。"""
        return httpx.Response(500, text="upstream error")

    async def exercise():
        """收集事件，确认失败被转换为可读事件。"""
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            events = []
            async for item in stream_agent(
                make_settings(),
                client,
                None,  # type: ignore[arg-type]
                ConfirmationStore(300),
                [ChatMessage(role="user", content="你好")],
                [],
                "",
                observer=observer,
            ):
                events.append(item)
        return events

    events = asyncio.run(exercise())
    assert any(name == "error" and payload["code"] == "llm_unavailable" for name, payload in events)
    model_spans = [span for span in observer.spans if span["span_kind"] == "model"]
    assert len(model_spans) == 1
    assert model_spans[0]["status"] == "error"
    assert model_spans[0]["error"]["code"] == "llm_unavailable"


def test_observer_persist_failure_does_not_raise():
    """数据库写入异常被观测层吞掉并返回 False，不向聊天调用方传播。"""
    observer = RunObserver(str(uuid4()), title="失败隔离")
    observer.add_span("node", "prepare", duration_ms=5)
    assert asyncio.run(
        persist_observer(
            BrokenPool(),  # type: ignore[arg-type]
            observer,
            "completed",
            "completed",
        )
    ) is False


def test_aggregate_metrics_calculates_rates_latency_tokens_and_distributions():
    """固定夹具验证成功/失败率、P95、平均 TTFT、token、工具失败率与原因分布。"""
    runs = [
        {
            "id": "r1",
            "status": "completed",
            "duration_ms": 1000,
        },
        {
            "id": "r2",
            "status": "completed",
            "duration_ms": 3000,
        },
        {
            "id": "r3",
            "status": "failed",
            "duration_ms": 2000,
        },
        {
            "id": "r4",
            "status": "stopped",
            "duration_ms": 500,
        },
        {
            "id": "r5",
            "status": "waiting_confirmation",
            "duration_ms": 9000,
        },
        {
            "id": "r6",
            "status": "running",
            "duration_ms": 0,
        },
    ]
    spans = [
        {
            "run_id": "r1",
            "span_kind": "model",
            "name": "gpt-a",
            "model_name": "gpt-a",
            "status": "ok",
            "started_at": "2026-12-23T01:00:00+00:00",
            "duration_ms": 400,
            "ttft_ms": 100,
            "input_tokens": 10,
            "output_tokens": 5,
            "total_tokens": 15,
        },
        {
            "run_id": "r2",
            "span_kind": "model",
            "name": "gpt-a",
            "model_name": "gpt-a",
            "status": "ok",
            "started_at": "2026-12-23T01:01:00+00:00",
            "duration_ms": 600,
            "ttft_ms": 200,
            "input_tokens": 20,
            "output_tokens": 10,
            "total_tokens": 30,
        },
        {
            "run_id": "r2",
            "span_kind": "model",
            "name": "gpt-a",
            "model_name": "gpt-a",
            "status": "ok",
            "started_at": "2026-12-23T01:01:05+00:00",
            "duration_ms": 700,
            "ttft_ms": 999,
            "input_tokens": 8,
            "output_tokens": 2,
            "total_tokens": 10,
        },
        {
            "run_id": "r1",
            "span_kind": "node",
            "name": "decide",
            "status": "ok",
            "started_at": "2026-12-23T01:00:00+00:00",
            "duration_ms": 400,
        },
        {
            "run_id": "r2",
            "span_kind": "node",
            "name": "decide",
            "status": "ok",
            "started_at": "2026-12-23T01:01:00+00:00",
            "duration_ms": 700,
        },
        {
            "run_id": "r1",
            "span_kind": "retrieval",
            "name": "retrieval.rerank",
            "status": "ok",
            "started_at": "2026-12-23T01:00:00+00:00",
            "duration_ms": 120,
        },
    ]
    tools = [
        {"run_id": "r1", "tool_name": "get_inventory", "status": "ok", "duration_ms": 100},
        {
            "run_id": "r2",
            "tool_name": "get_inventory",
            "status": "pending_confirmation",
            "duration_ms": 200,
        },
        {"run_id": "r3", "tool_name": "get_inventory", "status": "error", "duration_ms": 300},
    ]
    feedback = [
        {"rating": 1, "reasons": []},
        {"rating": -1, "reasons": ["wrong_answer", "incomplete"]},
        {"rating": -1, "reasons": ["wrong_answer"]},
    ]

    metrics = aggregate_metrics(runs, spans, tools, feedback, {"agent": 1})

    assert metrics["runs"]["total"] == 6
    assert metrics["runs"]["terminal"] == 4
    assert metrics["runs"]["completed"] == 2
    assert metrics["runs"]["failed"] == 1
    assert metrics["runs"]["stopped"] == 1
    assert metrics["runs"]["success_rate"] == 0.5
    assert metrics["runs"]["failure_rate"] == 0.5
    assert metrics["runs"]["avg_duration_ms"] == 1625.0
    assert metrics["runs"]["p95_duration_ms"] == 2850.0
    assert metrics["models"]["calls"] == 3
    assert metrics["models"]["avg_ttft_ms"] == 150.0
    assert metrics["models"]["input_tokens"] == 38
    assert metrics["models"]["output_tokens"] == 17
    assert metrics["models"]["total_tokens"] == 55
    assert metrics["nodes"][0]["name"] == "decide"
    assert metrics["nodes"][0]["count"] == 2
    assert metrics["retrieval"][0]["name"] == "retrieval.rerank"
    assert metrics["tools"]["calls"] == 3
    assert metrics["tools"]["failure_rate"] == 0.3333
    assert metrics["tools"]["distribution"][0]["success_count"] == 2
    assert metrics["tools"]["distribution"][0]["failure_count"] == 1
    assert metrics["feedback"]["likes"] == 1
    assert metrics["feedback"]["dislikes"] == 2
    reasons = {item["reason"]: item["count"] for item in metrics["feedback"]["reasons"]}
    assert reasons == {"wrong_answer": 2, "incomplete": 1}
    assert metrics["bad_cases"]["agent"] == 1


def test_feedback_store_upsert_uses_current_user_and_rejects_other_run():
    """反馈写入带当前用户唯一键，关联他人运行在写入前被拒绝。"""
    run_id = str(uuid4())
    message_id = str(uuid4())

    def handler(sql: str, params: Any):
        """根据 SQL 关键字返回运行归属与反馈行。"""
        if "FROM ai.runs" in sql:
            return [{"user_id": "u1", "thread_id": "thread-1"}]
        if "INSERT INTO ai.feedback" in sql:
            return [
                {
                    "id": str(uuid4()),
                    "user_id": "u1",
                    "run_id": run_id,
                    "thread_id": "thread-1",
                    "message_id": message_id,
                    "rating": -1,
                    "reasons": ["wrong_answer"],
                    "comment": "数据不对",
                    "created_at": "2026-12-23T01:00:00+00:00",
                    "updated_at": "2026-12-23T01:00:00+00:00",
                }
            ]
        return []

    pool = FakePool(handler)
    store = ObservabilityStore(pool)  # type: ignore[arg-type]
    item = asyncio.run(
        store.upsert_feedback(
            "u1",
            {
                "run_id": run_id,
                "thread_id": "",
                "message_id": message_id,
                "rating": -1,
                "reasons": ["wrong_answer"],
                "comment": "数据不对",
            },
        )
    )
    assert item["rating"] == -1
    assert item["thread_id"] == "thread-1"
    insert_sql, insert_params = next(
        call for call in pool.connection_object.calls if "INSERT INTO ai.feedback" in call[0]
    )
    assert "ON CONFLICT (user_id, message_id) DO UPDATE" in insert_sql
    assert insert_params[1] == "u1"
    assert insert_params[4] == message_id

    def other_owner(sql: str, params: Any):
        """模拟运行属于另一个用户。"""
        if "FROM ai.runs" in sql:
            return [{"user_id": "u2", "thread_id": "thread-2"}]
        return []

    other_store = ObservabilityStore(FakePool(other_owner))  # type: ignore[arg-type]
    with pytest.raises(PermissionError):
        asyncio.run(
            other_store.upsert_feedback(
                "u1",
                {
                    "run_id": run_id,
                    "message_id": message_id,
                    "rating": 1,
                    "reasons": [],
                    "comment": "",
                },
            )
        )


def test_feedback_store_delete_is_scoped_to_current_user():
    """撤销反馈的 DELETE 同时带用户 ID 与消息 ID，不能删除他人反馈。"""
    pool = FakePool(
        lambda sql, params: [{"id": str(uuid4())}]
        if "DELETE FROM ai.feedback" in sql
        else []
    )
    store = ObservabilityStore(pool)  # type: ignore[arg-type]
    deleted = asyncio.run(store.delete_feedback("u1", "message-1"))
    assert deleted is True
    sql, params = pool.connection_object.calls[0]
    assert "WHERE user_id = %s AND message_id = %s" in sql
    assert params == ("u1", "message-1")


def _mock_session(monkeypatch):
    """按令牌返回管理员或普通用户，验证路由复用登录会话。"""

    async def fake_session(_self, authorization: str):
        """根据 Authorization 区分角色与用户 ID。"""
        if authorization == "Bearer admin-token":
            return {"id": "admin-1", "role": "admin"}
        if authorization == "Bearer user-token":
            return {"id": "user-1", "role": "user"}
        raise AssertionError(f"unexpected authorization: {authorization}")

    monkeypatch.setattr(BusinessAPI, "session", fake_session)


def test_observability_api_rejects_non_admin_and_uses_admin_gate(monkeypatch):
    """普通用户访问汇总、列表、详情和 Bad Case 接口均返回 403。"""
    _mock_session(monkeypatch)

    async def fake_summary(self, start, end):
        """返回最小聚合结构。"""
        return {"range": {"from": start.isoformat(), "to": end.isoformat()}, "runs": {}}

    async def fake_runs(self, **kwargs):
        """返回空运行列表。"""
        return {"items": [], "total": 0, "page": 1, "page_size": 20}

    monkeypatch.setattr(ObservabilityStore, "summary", fake_summary)
    monkeypatch.setattr(ObservabilityStore, "list_runs", fake_runs)
    headers = {"Authorization": "Bearer user-token"}
    admin_headers = {"Authorization": "Bearer admin-token"}
    with TestClient(app) as client:
        for path in [
            "/api/ai/observability/summary",
            "/api/ai/observability/runs",
            "/api/ai/observability/bad-cases",
        ]:
            assert client.get(path, headers=headers).status_code == 403
        assert client.get("/api/ai/observability/summary").status_code == 401
        assert client.get("/api/ai/observability/summary", headers=admin_headers).status_code == 200
        assert client.get("/api/ai/observability/runs", headers=admin_headers).status_code == 200


def test_feedback_api_requires_login_validates_reason_and_uses_current_user(monkeypatch):
    """反馈接口拒绝匿名与非法原因，并始终使用当前会话用户 ID。"""
    _mock_session(monkeypatch)
    captured: dict[str, Any] = {}

    async def fake_upsert(self, user_id: str, payload: dict[str, Any]):
        """记录路由传给仓储的用户与载荷。"""
        captured["user_id"] = user_id
        captured["payload"] = payload
        return {
            "id": str(uuid4()),
            "user_id": user_id,
            "run_id": str(payload.get("run_id") or ""),
            "thread_id": str(payload.get("thread_id") or ""),
            "message_id": payload["message_id"],
            "rating": payload["rating"],
            "reasons": payload["reasons"],
            "comment": payload["comment"],
            "created_at": "2026-12-23T01:00:00+00:00",
            "updated_at": "2026-12-23T01:00:00+00:00",
        }

    async def fake_delete(self, user_id: str, message_id: str):
        """记录撤销操作使用的用户和消息。"""
        captured["deleted"] = (user_id, message_id)
        return True

    monkeypatch.setattr(ObservabilityStore, "upsert_feedback", fake_upsert)
    monkeypatch.setattr(ObservabilityStore, "delete_feedback", fake_delete)
    headers = {"Authorization": "Bearer user-token"}
    base = {
        "message_id": "msg-1",
        "thread_id": "thread-1",
        "run_id": str(uuid4()),
        "rating": -1,
        "reasons": ["incomplete"],
        "comment": "  缺少明细  ",
    }
    with TestClient(app) as client:
        assert client.post("/api/ai/feedback", json=base).status_code == 401
        assert (
            client.post(
                "/api/ai/feedback",
                headers=headers,
                json={**base, "reasons": []},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/ai/feedback",
                headers=headers,
                json={**base, "rating": 1},
            ).status_code
            == 422
        )
        saved = client.post("/api/ai/feedback", headers=headers, json=base)
        assert saved.status_code == 200
        assert captured["user_id"] == "user-1"
        assert captured["payload"]["comment"] == "缺少明细"
        revoked = client.delete(
            "/api/ai/feedback",
            headers=headers,
            params={"message_id": "msg-1"},
        )
        assert revoked.status_code == 200
        assert revoked.json()["deleted"] is True
        assert captured["deleted"] == ("user-1", "msg-1")


def test_bad_case_export_yaml_matches_existing_eval_formats():
    """导出只生成候选片段，字段结构与 cases.yaml / rag_queries.yaml 一致。"""
    base_case = {
        "id": str(uuid4()),
        "run_id": str(uuid4()),
        "question": "抗磨液压油清单为什么不对",
        "note": "回答漏掉规格",
        "feedback_reasons": ["incomplete"],
        "candidate": {
            "expected_tools": ["get_inventory"],
            "expect": {"final_contains": "46#"},
        },
    }
    agent_yaml = build_bad_case_export_yaml([base_case], "agent")
    agent_data = yaml.safe_load(agent_yaml)
    assert list(agent_data.keys()) == ["cases"]
    assert agent_data["cases"][0]["input"] == "抗磨液压油清单为什么不对"
    assert agent_data["cases"][0]["expected_tools"] == ["get_inventory"]
    assert agent_data["cases"][0]["expect"] == {"final_contains": "46#"}
    assert agent_data["cases"][0]["source_run_id"] == base_case["run_id"]

    rag_case = {
        **base_case,
        "candidate": {
            "category": "single_turn",
            "gold": [{"doc": "d01", "contains": "评分达到70分"}],
            "reference_answer": "70 分",
        },
    }
    rag_yaml = build_bad_case_export_yaml([rag_case], "rag")
    rag_data = yaml.safe_load(rag_yaml)
    assert list(rag_data.keys()) == ["queries"]
    assert rag_data["queries"][0]["query"] == "抗磨液压油清单为什么不对"
    assert rag_data["queries"][0]["gold"][0]["doc"] == "d01"
    assert rag_data["queries"][0]["reference_answer"] == "70 分"

    existing = yaml.safe_load(
        (AI_ROOT / "tests" / "eval" / "cases.yaml").read_text(encoding="utf-8")
    )
    assert len(existing["cases"]) == 20


def test_classify_run_outcome_covers_waiting_cancel_and_errors():
    """等待确认不进入失败统计，取消为 stopped，错误优先覆盖 completed。"""
    assert classify_run_outcome("", pending_confirmation=True) == (
        "waiting_confirmation",
        "confirmation_pending",
    )
    assert classify_run_outcome("cancelled") == ("stopped", "cancelled")
    assert classify_run_outcome(
        "completed",
        error={"code": "llm_unavailable"},
    ) == ("failed", "llm_unavailable")
    assert classify_run_outcome("completed") == ("completed", "completed")


def test_run_detail_recomputes_totals_from_timeline():
    """详情查询没有列表子查询时，按实际模型 span 与工具记录回填统计字段。"""
    run_id = str(uuid4())
    span_ids = [str(uuid4()), str(uuid4())]
    tool_id = str(uuid4())

    def handler(sql: str, params: Any):
        """按详情查询顺序返回运行、span、工具、反馈和 Bad Case 夹具。"""
        if "FROM ai.runs" in sql:
            return [
                {
                    "id": run_id,
                    "user_id": "u1",
                    "thread_id": "thread-1",
                    "conversation_id": None,
                    "title": "查库存",
                    "status": "completed",
                    "stop_reason": "completed",
                    "error": None,
                    "metadata": {"question": "查库存", "answer": "库存正常"},
                    "duration_ms": 800,
                    "created_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                    "finished_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                    "updated_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                }
            ]
        if "FROM ai.spans" in sql:
            return [
                {
                    "id": span_ids[0],
                    "run_id": run_id,
                    "span_kind": "node",
                    "name": "decide",
                    "status": "ok",
                    "started_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                    "ended_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                    "duration_ms": 600,
                },
                {
                    "id": span_ids[1],
                    "run_id": run_id,
                    "span_kind": "model",
                    "name": "test-model",
                    "status": "ok",
                    "started_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                    "ended_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                    "duration_ms": 500,
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "total_tokens": 15,
                    "model_name": "test-model",
                    "prompt_version": "prompt@1",
                },
            ]
        if "FROM ai.tool_traces" in sql:
            return [
                {
                    "id": tool_id,
                    "run_id": run_id,
                    "tool_name": "get_inventory",
                    "status": "ok",
                    "duration_ms": 100,
                    "created_at": datetime(2026, 12, 23, 1, 0, tzinfo=UTC),
                }
            ]
        return []

    store = ObservabilityStore(FakePool(handler))  # type: ignore[arg-type]
    detail = asyncio.run(store.run_detail(run_id))
    assert detail is not None
    assert detail["run"]["token_total"] == 15
    assert detail["run"]["span_count"] == 2
    assert detail["run"]["tool_call_count"] == 1
    assert {item["kind"] for item in detail["timeline"]} == {"span", "tool"}


def test_chat_reuses_unified_run_id_for_stream_and_persist(monkeypatch):
    """聊天路由把同一运行 UUID 传给图、观测器与落库，保证工具 trace 可关联。"""
    _mock_session(monkeypatch)
    captured: dict[str, Any] = {}

    async def fake_stream_agent(*args, **kwargs):
        """记录图收到的运行 ID，并返回一段最小回答。"""
        captured["kwargs_run_id"] = kwargs.get("run_id")
        captured["observer_run_id"] = kwargs["observer"].run_id
        yield "token", {"content": "好的"}

    async def fake_persist(*args, **kwargs):
        """记录观测落库使用的运行 ID 与终态。"""
        captured["persist_run_id"] = args[1].run_id
        captured["persist_status"] = args[2]
        return True

    async def noop(*args, **kwargs):
        """跳过任务与偏好的数据库读写。"""
        return None

    class FakeConversationStore:
        """提供固定会话 ID，避免单测写入真实会话表。"""

        async def ensure(self, user_id: str, requested_id: str | None, first_message: str):
            """返回固定会话 UUID。"""
            return {"id": str(uuid4()), "title": first_message}

        async def append_message(self, *args, **kwargs):
            """返回稳定的助手消息 UUID。"""
            return str(uuid4())

    monkeypatch.setattr("app.routers.api.stream_agent", fake_stream_agent)
    monkeypatch.setattr("app.routers.api.persist_observer", fake_persist)
    monkeypatch.setattr("app.routers.api.start_task", noop)
    monkeypatch.setattr("app.routers.api.finish_task", noop)
    monkeypatch.setattr("app.routers.api.PreferenceStore.get", noop)
    with TestClient(app) as client:
        app.state.settings = make_settings()
        app.state.conversations = FakeConversationStore()
        response = client.post(
            "/api/ai/chat",
            headers={"Authorization": "Bearer user-token"},
            json={
                "messages": [{"role": "user", "content": "你好"}],
                "use_knowledge_base": False,
            },
        )
    assert response.status_code == 200
    assert (
        captured["kwargs_run_id"]
        == captured["observer_run_id"]
        == captured["persist_run_id"]
    )
    assert captured["persist_status"] == "completed"
    assert (
        f'event: run\ndata: {{"run_id": "{captured["persist_run_id"]}", "thread_id"'
        in response.text
    )
