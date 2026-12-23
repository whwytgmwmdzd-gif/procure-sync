"""RAG 答案正确率评测：用真实模型回答并由 LLM-as-Judge 对比改造前后。

复用 rag_eval 的语料、索引、改写缓存和精排，只对带 reference_answer 的
查询执行；评测结果写入 docs/rag-answer-eval.md，不打印任何密钥。
"""

import argparse
import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rag_eval  # noqa: E402

from app.config import Settings  # noqa: E402
from app.llm import get_adapter  # noqa: E402
from app.services.query_rewrite import extract_json_object  # noqa: E402

# 每条答案最多注入 3 个片段，与聊天默认 AI_KB_TOP_K 保持一致。
CONTEXT_K = 3

ANSWER_PROMPT = """你是采购制度问答助手。请只依据下面给出的资料回答问题，不要编造资料中没有的金额、
期限、审批层级或供应商名称。资料不足时请明确说明“资料未覆盖”。
回答使用简洁中文，先给结论，再给依据。"""

JUDGE_PROMPT = """你是严格的采购制度答案评审。请根据参考要点和资料，分别判断答案 A、
答案 B 是否正确、
是否只使用了资料中的事实、是否遗漏关键数字或审批层级。
只输出 JSON，不要输出解释或 Markdown：
{"baseline_correct": true/false, "full_correct": true/false,
 "winner": "baseline|full|tie", "reason": "不超过80字的中文理由"}"""


def build_context(index: rag_eval.EvalIndex, keys: list[str]) -> str:
    """把检索片段键还原为带编号的上下文，供答案模型引用。"""
    by_key = {chunk.key: chunk for chunk in index.chunks}
    blocks = []
    for position, key in enumerate(keys[:CONTEXT_K], start=1):
        chunk = by_key.get(key)
        if chunk is None:
            continue
        blocks.append(f"[{position}] 来源：{chunk.doc_id}\n{chunk.content}")
    return "\n\n".join(blocks) if blocks else "（没有检索到相关资料）"


def select_pairs(queries: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """按类别轮转抽取问答对，避免 20 条样本全部落在单轮查询。"""
    if limit <= 0 or limit >= len(queries):
        return queries
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in queries:
        groups.setdefault(str(row.get("category") or "uncategorized"), []).append(row)
    ordered_categories = list(groups)
    selected: list[dict[str, Any]] = []
    while len(selected) < limit and ordered_categories:
        remaining: list[str] = []
        for category in ordered_categories:
            if len(selected) >= limit:
                break
            if groups[category]:
                selected.append(groups[category].pop(0))
            if groups[category]:
                remaining.append(category)
        ordered_categories = remaining
    return selected


async def complete(
    settings: Settings,
    http: httpx.AsyncClient,
    messages: list[dict[str, str]],
    timeout_seconds: float = 45,
) -> str:
    """用现有 OpenAI 兼容适配器完成一次非流式调用。"""
    async with asyncio.timeout(timeout_seconds):
        return await get_adapter(settings.llm_provider).complete_chat(
            settings,
            http,
            messages,
            time.monotonic() + timeout_seconds,
        )


async def answer_question(
    settings: Settings,
    http: httpx.AsyncClient,
    index: rag_eval.EvalIndex,
    row: dict[str, Any],
    embeddings: rag_eval.EmbeddingCache,
    rewrite_cache: rag_eval.RewriteCache,
    reranker: Any,
    mode: str,
    timeout_seconds: float = 45,
) -> tuple[str, str]:
    """按指定模式检索并生成答案，返回 (答案, 上下文)。"""
    keys, _ = await rag_eval.rank_query(
        index,
        row,
        mode,
        settings,
        http,
        embeddings,
        rewrite_cache,
        reranker,
    )
    context = build_context(index, keys)
    messages = [
        {"role": "system", "content": ANSWER_PROMPT},
        {
            "role": "user",
            "content": f"资料：\n{context}\n\n问题：{row['query']}",
        },
    ]
    return await complete(settings, http, messages, timeout_seconds), context


async def judge_pair(
    settings: Settings,
    http: httpx.AsyncClient,
    row: dict[str, Any],
    baseline_answer: str,
    full_answer: str,
    baseline_context: str,
    full_context: str,
    timeout_seconds: float = 45,
) -> dict[str, Any]:
    """让同一模型对比两版答案，返回结构化正确性判断。"""
    messages = [
        {"role": "system", "content": JUDGE_PROMPT},
        {
            "role": "user",
            "content": (
                f"问题：{row['query']}\n"
                f"参考要点：{row['reference_answer']}\n\n"
                f"答案 A（baseline）的资料：\n{baseline_context}\n"
                f"答案 A：\n{baseline_answer}\n\n"
                f"答案 B（full）的资料：\n{full_context}\n"
                f"答案 B：\n{full_answer}"
            ),
        },
    ]
    raw = await complete(settings, http, messages, timeout_seconds=timeout_seconds)
    data = extract_json_object(raw)
    winner = str(data.get("winner") or "tie")
    if winner not in {"baseline", "full", "tie"}:
        winner = "tie"
    return {
        "baseline_correct": bool(data.get("baseline_correct")),
        "full_correct": bool(data.get("full_correct")),
        "winner": winner,
        "reason": str(data.get("reason") or "")[:200],
    }


def render_report(
    rows: list[dict[str, Any]],
    settings: Settings,
    provider_identity: str,
    errors: list[str],
) -> str:
    """生成答案正确率报告，明确记录模型、样本与未完成项。"""
    completed = [row for row in rows if row.get("judgement")]
    baseline_correct = sum(1 for row in completed if row["judgement"]["baseline_correct"])
    full_correct = sum(1 for row in completed if row["judgement"]["full_correct"])
    wins = {
        name: sum(1 for row in completed if row["judgement"]["winner"] == name)
        for name in ("baseline", "full", "tie")
    }
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    lines = [
        "# RAG 答案正确率评测",
        "",
        f"- 运行时间：{now}",
        f"- 回答与评判模型：`{settings.llm_model}`",
        f"- 向量提供方：`{provider_identity}`",
        f"- 样本数量：{len(rows)}；完成评判：{len(completed)}；失败：{len(errors)}",
        "",
        "## 汇总",
        "",
        "| 模式 | 正确数 | 正确率 |",
        "| --- | --- | --- |",
        f"| baseline | {baseline_correct}/{len(completed)} | "
        f"{(baseline_correct / len(completed) * 100 if completed else 0):.1f}% |",
        f"| full | {full_correct}/{len(completed)} | "
        f"{(full_correct / len(completed) * 100 if completed else 0):.1f}% |",
        "",
        "| 对比结果 | 数量 |",
        "| --- | --- |",
        f"| full 更好 | {wins['full']} |",
        f"| baseline 更好 | {wins['baseline']} |",
        f"| 平局 | {wins['tie']} |",
        "",
        "## 逐题结果",
        "",
        "| 编号 | 问题 | baseline | full | 胜者 | 理由 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        judgement = row.get("judgement")
        if not judgement:
            lines.append(f"| {row['id']} | {row['query']} | 失败 | 失败 | - | - |")
            continue
        lines.append(
            f"| {row['id']} | {row['query']} | "
            f"{'正确' if judgement['baseline_correct'] else '错误'} | "
            f"{'正确' if judgement['full_correct'] else '错误'} | "
            f"{judgement['winner']} | {judgement['reason']} |"
        )
    if errors:
        lines.extend(["", "## 失败记录", ""])
        lines.extend(f"- {item}" for item in errors)
    lines.extend(
        [
            "",
            "## 局限",
            "",
            "- 评判模型与回答模型相同，存在自偏好和位置偏差；A 固定为 baseline，B 固定为 full。",
            "- 参考要点由人工按语料整理，不等同于业务专家终审。",
            f"- 该结果只反映本机模型与本次 {len(rows)} 条样本，不能替代真实用户验收。",
            "",
        ]
    )
    return "\n".join(lines)


async def run_evaluation(
    settings: Settings,
    limit: int = 20,
    embedding_mode: str = "auto",
    timeout_seconds: float = 45,
    refresh_rewrites: bool = False,
) -> dict[str, Any]:
    """执行检索、回答和评判，返回逐题结果、报告与失败明细。"""
    documents = rag_eval.load_corpus()
    queries = [
        row
        for row in rag_eval.load_queries()
        if str(row.get("reference_answer") or "").strip()
    ]
    queries = select_pairs(queries, limit)
    chunks = rag_eval.build_chunks(documents, settings)
    index = rag_eval.EvalIndex(documents, chunks)
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10)) as http:
        provider = await rag_eval.create_provider(settings, http, embedding_mode)
        embeddings = rag_eval.EmbeddingCache(provider)
        vectors = await embeddings.embed([chunk.content for chunk in chunks])
        for chunk, vector in zip(chunks, vectors, strict=True):
            chunk.embedding = vector
        rewrite_cache = rag_eval.RewriteCache(
            rag_eval.EVAL_DIR / "rewrite_cache.json",
            settings,
            refresh=refresh_rewrites,
        )
        reranker = rag_eval.create_reranker(settings, http)
        for row in queries:
            print(f"评测 {row['id']}：{row['query']}")
            item = {"id": row["id"], "query": row["query"], "judgement": None}
            try:
                baseline_answer, baseline_context = await answer_question(
                    settings,
                    http,
                    index,
                    row,
                    embeddings,
                    rewrite_cache,
                    reranker,
                    "baseline",
                    timeout_seconds,
                )
                full_answer, full_context = await answer_question(
                    settings,
                    http,
                    index,
                    row,
                    embeddings,
                    rewrite_cache,
                    reranker,
                    "full",
                    timeout_seconds,
                )
                item["judgement"] = await judge_pair(
                    settings,
                    http,
                    row,
                    baseline_answer,
                    full_answer,
                    baseline_context,
                    full_context,
                    timeout_seconds,
                )
            except Exception as error:  # noqa: BLE001
                message = f"{row['id']}：{type(error).__name__}: {error}"
                print(f"  失败：{message}")
                errors.append(message)
            rows.append(item)
        report = render_report(rows, settings, provider.identity, errors)
        return {
            "rows": rows,
            "report": report,
            "settings": settings,
            "provider_identity": provider.identity,
            "errors": errors,
        }


async def run(limit: int) -> tuple[list[dict[str, Any]], str, Settings]:
    """兼容旧调用：使用环境配置执行一次答案评测。"""
    settings = rag_eval.evaluation_settings()
    summary = await run_evaluation(settings, limit=limit)
    return summary["rows"], summary["report"], summary["settings"]


def main() -> int:
    """解析参数并写出答案评测报告。"""
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="RAG 答案正确率评测")
    parser.add_argument("--limit", type=int, default=20, help="参与评测的问答对数量")
    parser.add_argument("--embedding", choices=("auto", "hash"), default="auto")
    parser.add_argument("--timeout", type=float, default=45, help="单次回答或评判超时秒数")
    parser.add_argument("--refresh-rewrites", action="store_true", help="忽略改写缓存重新生成")
    parser.add_argument("--no-write", action="store_true", help="只打印，不写文档")
    args = parser.parse_args()
    settings = rag_eval.evaluation_settings()
    summary = asyncio.run(
        run_evaluation(
            settings,
            limit=args.limit,
            embedding_mode=args.embedding,
            timeout_seconds=args.timeout,
            refresh_rewrites=args.refresh_rewrites,
        )
    )
    report = summary["report"]
    print(report)
    if not args.no_write:
        target = rag_eval.REPO_ROOT / "docs" / "rag-answer-eval.md"
        target.write_text(report, encoding="utf-8")
        print(f"报告已写入 {target}")
    return 0 if not summary["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
