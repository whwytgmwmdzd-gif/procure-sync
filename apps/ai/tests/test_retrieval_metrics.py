"""检索指标 Recall、MRR 与 nDCG 的计算口径。"""

import math

from app.services.retrieval_metrics import (
    evaluate_rankings,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
)


def test_recall_and_mrr_with_multiple_gold_chunks():
    """两个相关片段分别命中第 2、4 位时按集合计算召回。"""
    ranked = ["a", "b", "c", "d", "e"]
    relevant = {"b", "d"}
    assert recall_at_k(ranked, relevant, 3) == 0.5
    assert recall_at_k(ranked, relevant, 5) == 1.0
    assert reciprocal_rank(ranked, relevant) == 0.5


def test_recall_returns_zero_without_gold():
    """没有相关标注时召回和 MRR 都按 0 处理，避免除零。"""
    assert recall_at_k(["a"], set(), 3) == 0.0
    assert reciprocal_rank(["a"], set()) == 0.0
    assert ndcg_at_k(["a"], set(), 3) == 0.0


def test_ndcg_matches_manual_binary_calculation():
    """二值增益 nDCG 与手算折损值一致。"""
    ranked = ["a", "b", "c", "d", "e"]
    relevant = {"b", "d"}
    dcg = 1 / math.log2(3) + 1 / math.log2(5)
    idcg = 1 + 1 / math.log2(3)
    assert ndcg_at_k(ranked, relevant, 5) == dcg / idcg
    # 理想排序命中前两位时 nDCG 为 1。
    assert ndcg_at_k(["b", "d", "a"], relevant, 5) == 1.0


def test_evaluate_rankings_averages_queries():
    """多查询指标按查询平均，并保留四位小数。"""
    result = evaluate_rankings(
        [["a", "b"], ["x", "y"]],
        [{"a"}, {"z"}],
        ks=(1, 2),
    )
    assert result["recall@1"] == 0.5
    assert result["recall@2"] == 0.5
    assert result["mrr"] == 0.5
    assert result["ndcg@1"] == 0.5
