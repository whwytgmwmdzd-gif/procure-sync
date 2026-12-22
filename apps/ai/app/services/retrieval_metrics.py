"""检索排序指标：Recall@K、MRR 与 nDCG@K，使用二值相关性。"""

import math
from collections.abc import Iterable, Sequence


def recall_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """命中相关片段数除以相关片段总数；没有标注时按 0 处理。"""
    gold = set(relevant)
    if not gold or k <= 0:
        return 0.0
    return len(set(ranked[:k]) & gold) / len(gold)


def reciprocal_rank(ranked: Sequence[str], relevant: Iterable[str]) -> float:
    """首个相关片段排名的倒数；没有命中时返回 0。"""
    gold = set(relevant)
    for rank, key in enumerate(ranked, start=1):
        if key in gold:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """二值增益 nDCG@K，按命中位置折损并用理想排序归一化。"""
    gold = set(relevant)
    if not gold or k <= 0:
        return 0.0
    dcg = 0.0
    for rank, key in enumerate(ranked[:k], start=1):
        if key in gold:
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(k, len(gold))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def evaluate_rankings(
    rankings: Sequence[Sequence[str]],
    relevant_sets: Sequence[Iterable[str]],
    ks: Sequence[int] = (3, 5),
) -> dict[str, float]:
    """对多组查询排序取平均指标，返回可直接写入报告的字典。"""
    if len(rankings) != len(relevant_sets):
        raise ValueError("排序结果与标注数量不一致")
    total = len(rankings)
    if not total:
        return {
            **{f"recall@{k}": 0.0 for k in ks},
            "mrr": 0.0,
            **{f"ndcg@{k}": 0.0 for k in ks},
        }
    result = {
        **{
            f"recall@{k}": sum(
                recall_at_k(ranked, gold, k)
                for ranked, gold in zip(rankings, relevant_sets, strict=True)
            )
            / total
            for k in ks
        },
        "mrr": sum(
            reciprocal_rank(ranked, gold)
            for ranked, gold in zip(rankings, relevant_sets, strict=True)
        )
        / total,
        **{
            f"ndcg@{k}": sum(
                ndcg_at_k(ranked, gold, k)
                for ranked, gold in zip(rankings, relevant_sets, strict=True)
            )
            / total
            for k in ks
        },
    }
    return {name: round(value, 4) for name, value in result.items()}
