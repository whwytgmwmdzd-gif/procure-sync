"""精排接口协议、排序结果与失败回退。"""

import asyncio

import httpx
from pydantic import SecretStr

from app.config import Settings
from app.services.rerank import (
    HTTPReranker,
    LocalCrossEncoderReranker,
    _apply_scores,
    _parse_score_rows,
    create_reranker,
    rerank_hits,
)


def _hit(content: str) -> dict:
    """构造精排所需的最小候选结构。"""
    return {
        "document_id": "d01",
        "filename": "制度.md",
        "chunk_index": 0,
        "content": content,
        "similarity": 0.6,
        "match": "vector",
    }


def test_parse_score_rows_supports_common_shapes():
    """兼容 SiliconFlow results、TEI 数组和索引映射三种响应。"""
    assert _parse_score_rows(
        {"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "score": 0.2}]}
    ) == {1: 0.9, 0: 0.2}
    assert _parse_score_rows({"results": [[0, 0.3], [1, 0.8]]}) == {0: 0.3, 1: 0.8}
    assert _parse_score_rows({"scores": {"1": "0.7"}}) == {1: 0.7}


def test_apply_scores_orders_and_keeps_missing_candidates():
    """按精排分稳定排序，接口未返回的候选按原顺序排在后面。"""
    hits = [_hit("第一条"), _hit("第二条"), _hit("第三条")]
    ranked = _apply_scores(hits, {"results": [{"index": 2, "score": 2.0}]}, 3)
    assert [row["content"] for row in ranked] == ["第三条", "第一条", "第二条"]
    assert ranked[0]["rerank_score"] == 2.0


def test_http_reranker_retries_with_tei_payload():
    """首轮 SiliconFlow 字段被 422 拒绝时，自动改用 TEI 字段重试。"""
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """记录请求体并按字段名模拟两种协议。"""
        import json

        payload = json.loads(request.content)
        calls.append(payload)
        if "documents" in payload:
            return httpx.Response(422, json={"detail": "documents not supported"})
        return httpx.Response(
            200,
            json={"results": [{"index": 1, "score": 3.0}, {"index": 0, "score": 1.0}]},
        )

    settings = Settings(
        rerank_enabled=True,
        rerank_provider="http",
        rerank_base_url="http://rerank.test",
        rerank_model="bge-reranker",
        rerank_api_key=SecretStr("test-key"),
    )

    async def run():
        """在 MockTransport 上执行一次精排。"""
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            reranker = HTTPReranker(settings, client)
            return await reranker.rerank("专家比例", [_hit("第一条"), _hit("第二条")], 2)

    ranked = asyncio.run(run())
    assert len(calls) == 2
    assert calls[1]["texts"] == ["第一条", "第二条"]
    assert ranked[0]["content"] == "第二条"


def test_rerank_hits_falls_back_on_provider_error():
    """提供方异常时返回原 RRF 前 top_k 条并给出回退原因。"""
    class BrokenReranker:
        """固定抛出网络错误的测试替身。"""

        identity = "broken"

        async def rerank(self, query, candidates, top_k):
            """模拟精排服务不可用。"""
            raise httpx.ConnectError("连接失败")

    hits = [_hit("第一条"), _hit("第二条")]
    ranked, reason = asyncio.run(
        rerank_hits(BrokenReranker(), "查询", hits, 1, 0.5)
    )
    assert [row["content"] for row in ranked] == ["第一条"]
    assert "ConnectError" in reason


def test_local_reranker_missing_model_falls_back():
    """本地模型目录缺失时不中断检索，而是回退粗排顺序。"""
    settings = Settings(
        rerank_enabled=True,
        rerank_provider="local",
        rerank_model_path="不存在的模型目录",
    )
    reranker = create_reranker(settings, None)
    assert isinstance(reranker, LocalCrossEncoderReranker)
    ranked, reason = asyncio.run(
        rerank_hits(reranker, "查询", [_hit("第一条")], 1, 2)
    )
    assert ranked[0]["content"] == "第一条"
    assert "精排模型目录不存在" in reason


def test_create_reranker_respects_switch():
    """关闭精排时不创建任何提供方。"""
    assert create_reranker(Settings(), None) is None
