"""检索管线：多查询 RRF 融合、阈值语义与精排回退。"""

import asyncio

from app.config import Settings
from app.services.documents import merge_ranked_lists
from app.services.query_rewrite import RewriteResult
from app.services.rag import retrieve_sources


def _hit(key: str, similarity: float, match: str = "vector") -> dict:
    """构造带 chunk_id 的检索候选，供 RRF 融合使用。"""
    doc_id, index = key.split("#")
    return {
        "chunk_id": key,
        "document_id": doc_id,
        "filename": f"{doc_id}.md",
        "chunk_index": int(index),
        "content": f"{doc_id} 的片段 {index}",
        "meta": {},
        "similarity": similarity,
        "match": match,
    }


def test_merge_ranked_lists_dedupes_across_queries():
    """同一片段被多个检索式召回时累加 RRF 分并只保留一条。"""
    first = [_hit("d01#0", 0.8), _hit("d02#0", 0.6)]
    second = [_hit("d02#0", 0.5), _hit("d03#0", 0.4)]
    merged = merge_ranked_lists([first, second], 3)
    assert [hit["document_id"] for hit in merged] == ["d02", "d01", "d03"]
    assert "chunk_id" not in merged[0]


def test_retrieve_sources_uses_rewrite_queries_and_keeps_thresholds(monkeypatch):
    """开启改写后按多个检索式召回，并保持原有向量/词法阈值。"""
    calls: list[str] = []

    async def fake_rewrite(query, history, settings, http):
        """固定返回两个检索式，避免调用真实模型。"""
        return RewriteResult(
            original=query,
            resolved="采购档案保存期限",
            queries=["采购档案保存期限", "档案 保存 10年"],
            used_llm=True,
        )

    async def fake_search(pool, provider, query, top_k):
        """按检索式返回不同候选，记录调用顺序。"""
        calls.append(query)
        if query == "采购档案保存期限":
            return {
                "embedding_provider": provider,
                "hits": [_hit("d27#0", 0.8), _hit("d99#0", 0.4)],
            }
        return {
            "embedding_provider": provider,
            "hits": [_hit("d27#0", 0.7), _hit("d28#0", 0.2, "lexical")],
        }

    monkeypatch.setattr("app.services.rag.rewrite_query", fake_rewrite)
    monkeypatch.setattr("app.services.rag.search_documents", fake_search)
    settings = Settings(query_rewrite_enabled=True, kb_top_k=3)
    selected, sources = asyncio.run(
        retrieve_sources(
            None,  # type: ignore[arg-type]
            "eval-provider",
            "这些档案要保存多久",
            3,
            0.45,
            settings=settings,
            history=[],
        )
    )
    assert calls == ["采购档案保存期限", "档案 保存 10年"]
    # 0.4 的向量命中低于 0.45 被过滤；0.2 的词法命中高于 0.15 保留。
    assert [hit["document_id"] for hit in selected] == ["d27", "d28"]
    assert sources[0]["match"] in {"vector", "hybrid"}


def test_retrieve_sources_keeps_single_query_behavior_when_disabled(monkeypatch):
    """开关关闭时只调用一次混合检索，返回顺序与升级前一致。"""
    calls: list[str] = []

    async def fake_search(pool, provider, query, top_k):
        """记录调用并返回两条命中。"""
        calls.append(query)
        return {
            "embedding_provider": provider,
            "hits": [_hit("d01#0", 0.9), _hit("d02#0", 0.5)],
        }

    monkeypatch.setattr("app.services.rag.search_documents", fake_search)
    selected, _ = asyncio.run(
        retrieve_sources(
            None,  # type: ignore[arg-type]
            "eval-provider",
            "供应商准入",
            3,
            0.45,
            settings=Settings(),
            history=[],
        )
    )
    assert calls == ["供应商准入"]
    assert [hit["document_id"] for hit in selected] == ["d01", "d02"]
