"""覆盖混合检索的合并与去重规则。"""

from app.services.documents import _merge_hits


def _row(chunk_id: str, similarity: float, match: str) -> dict:
    """构造与数据库查询结果同形的候选行。"""
    return {
        "chunk_id": chunk_id,
        "document_id": "doc-1",
        "filename": "制度.md",
        "chunk_index": 0,
        "content": "片段",
        "meta": {},
        "similarity": similarity,
        "match": match,
    }


def test_merge_hits_dedups_and_marks_hybrid():
    """同一片段同时被两路召回时只保留一条，相似度取较大值。"""
    vector = [_row("a", 0.82, "vector"), _row("b", 0.51, "vector")]
    lexical = [_row("b", 0.24, "lexical"), _row("c", 0.20, "lexical")]

    hits = _merge_hits(vector, lexical, 3)

    assert len(hits) == 3
    hybrid = next(hit for hit in hits if hit["chunk_index"] == 0 and hit["match"] == "hybrid")
    assert hybrid["similarity"] == 0.51
    # 词法独有命中也进入结果，保证制度条款这类精确词能被召回。
    assert any(hit["match"] == "lexical" for hit in hits)


def test_merge_hits_respects_top_k_and_orders_by_score():
    """结果按融合分降序截断，超出 top_k 的候选被丢弃。"""
    vector = [_row(str(index), 0.9 - index * 0.1, "vector") for index in range(5)]
    hits = _merge_hits(vector, [], 2)
    assert len(hits) == 2
    assert hits[0]["score"] >= hits[1]["score"]
