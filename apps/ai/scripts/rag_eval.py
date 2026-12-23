"""RAG 检索评测：语料 fixture、离线向量索引、四种模式和 Recall/MRR/nDCG。

脚本只读取 tests/eval 下的语料与查询，不写入生产数据库。向量优先使用本机
Ollama bge-m3-cpu，并在 tests/eval/.cache 缓存；不可用时回退 hash-v1。
"""

import argparse
import asyncio
import hashlib
import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

# 直接从源码目录导入，脚本无需安装服务包。
AI_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = AI_ROOT.parents[1]
EVAL_DIR = AI_ROOT / "tests" / "eval"
CACHE_DIR = EVAL_DIR / ".cache"
MODEL_DIR = EVAL_DIR / ".models" / "bge-reranker-base-onnx"
sys.path.insert(0, str(AI_ROOT))

from app.config import Settings, get_settings  # noqa: E402
from app.schemas.api import ChatMessage  # noqa: E402
from app.services.documents import (  # noqa: E402
    LEXICAL_MIN_SIMILARITY,
    _merge_hits,
    merge_ranked_lists,
    split_text,
)
from app.services.embedding import EmbeddingProvider, HashEmbedding, create_embedding  # noqa: E402
from app.services.query_rewrite import RewriteResult, rewrite_query  # noqa: E402
from app.services.rerank import create_reranker, rerank_hits  # noqa: E402
from app.services.retrieval_metrics import evaluate_rankings  # noqa: E402

# 缓存键包含提示词版本和模型名，改写提示调整后不会误用旧结果。
REWRITE_CACHE_VERSION = "rewrite-v1"
# pg_trgm 默认相似度阈值；内存索引用同一阈值筛选词法候选。
TRGM_THRESHOLD = 0.3
# 评测统一先召回 20 条候选，再按 K=3/5 截断，保证不同模式可公平比较。
RECALL_K = 20
TOP_K = 5


@dataclass
class EvalDocument:
    """评测语料中的一篇文档及其可复用元数据。"""

    # 稳定文档标识，查询标注用该值指向相关文档。
    doc_id: str
    # 展示用文件名，报告和片段来源保持一致。
    filename: str
    # 文档正文，上传到真实向量库时与之一致。
    content: str
    # 版本、生效时间、部门等元数据，便于后续 1B 复用。
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvalChunk:
    """切分后的评测片段，是检索与指标计算的最小单位。"""

    # 片段键，格式为“文档标识#片段序号”。
    key: str
    # 所属文档标识。
    doc_id: str
    # 从零开始的片段序号。
    chunk_index: int
    # 片段正文。
    content: str
    # 归一化后的稠密向量。
    embedding: list[float] = field(default_factory=list)


class EvalIndex:
    """内存检索索引，复现生产侧的向量＋词法 RRF 融合。"""

    def __init__(self, documents: list[EvalDocument], chunks: list[EvalChunk]):
        """保存文档与片段，并建立按文档分组的倒排映射。"""
        # 全部评测文档。
        self.documents = documents
        # 全部待检索片段。
        self.chunks = chunks
        # 文档标识到片段列表的映射，用于解析 gold 标注。
        self.by_document: dict[str, list[EvalChunk]] = {}
        for chunk in chunks:
            self.by_document.setdefault(chunk.doc_id, []).append(chunk)


class RewriteCache:
    """缓存真实模型改写结果，使 rewrite/full 模式在无外网时可复现。"""

    def __init__(self, path: Path, settings: Settings, refresh: bool = False):
        """加载已有缓存；refresh 为真时忽略旧值并重新调用模型。"""
        # 缓存文件位置，默认放在 tests/eval/rewrite_cache.json。
        self.path = path
        # 当前评测配置，用于生成稳定的缓存键。
        self.settings = settings
        # 是否强制重新生成。
        self.refresh = refresh
        # 磁盘缓存内容。
        self.rows: dict[str, dict[str, Any]] = {}
        if path.is_file() and not refresh:
            try:
                self.rows = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.rows = {}

    def _key(self, query: str, history: list[ChatMessage]) -> str:
        """按查询、历史和模型名生成稳定键，避免不同配置互相覆盖。"""
        payload = json.dumps(
            {
                "version": REWRITE_CACHE_VERSION,
                "model": self.settings.llm_model,
                "query": query,
                "history": [[row.role, row.content] for row in history],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    async def rewrite(
        self,
        query: str,
        history: list[ChatMessage],
        http: httpx.AsyncClient,
    ) -> RewriteResult:
        """优先返回缓存；未命中时调用真实模型并保存成功结果。"""
        key = self._key(query, history)
        cached = None if self.refresh else self.rows.get(key)
        if cached:
            # 缓存只保存可序列化字段，额外保留原始查询便于人工审计。
            return RewriteResult(
                original=str(cached.get("original") or query),
                resolved=str(cached.get("resolved") or query),
                queries=[str(item) for item in cached.get("queries") or [query]],
                used_llm=bool(cached.get("used_llm")),
                model=str(cached.get("model") or ""),
                error=str(cached.get("error") or ""),
                elapsed_ms=int(cached.get("elapsed_ms") or 0),
            )
        result = await rewrite_query(query, history, self.settings, http)
        if result.used_llm:
            self.rows[key] = {
                "query": query,
                "history": [[row.role, row.content] for row in history],
                "original": result.original,
                "resolved": result.resolved,
                "queries": result.queries,
                "used_llm": True,
                "model": result.model,
                "error": "",
                "elapsed_ms": result.elapsed_ms,
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.rows, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return result


def load_corpus() -> list[EvalDocument]:
    """读取新增语料和现有知识库文档，合并为统一文档列表。"""
    data = yaml.safe_load((EVAL_DIR / "corpus.yaml").read_text(encoding="utf-8"))
    documents = [
        EvalDocument(
            doc_id=str(row["id"]),
            filename=str(row["filename"]),
            content=str(row["content"]).strip(),
            meta={
                "title": row.get("title", ""),
                "department": row.get("department", ""),
                "version": row.get("version", ""),
                "effective_from": row.get("effective_from", ""),
                "category": row.get("category", ""),
            },
        )
        for row in data.get("documents", [])
    ]
    for row in data.get("existing_documents", []):
        path = REPO_ROOT / str(row["path"])
        if not path.is_file():
            raise FileNotFoundError(f"评测语料缺少文件：{path}")
        documents.append(
            EvalDocument(
                doc_id=str(row["id"]),
                filename=str(row["filename"]),
                content=path.read_text(encoding="utf-8").strip(),
                meta={
                    "title": row.get("title", ""),
                    "department": row.get("department", ""),
                    "version": row.get("version", ""),
                    "effective_from": row.get("effective_from", ""),
                    "category": row.get("category", ""),
                    "source_path": str(row["path"]),
                },
            )
        )
    return documents


def load_queries() -> list[dict[str, Any]]:
    """读取 80 条查询及其 gold 标注。"""
    data = yaml.safe_load((EVAL_DIR / "rag_queries.yaml").read_text(encoding="utf-8"))
    return list(data.get("queries", []))


def build_chunks(documents: list[EvalDocument], settings: Settings) -> list[EvalChunk]:
    """按生产切分参数生成片段，保证评测单位与知识库一致。"""
    chunks: list[EvalChunk] = []
    for document in documents:
        for index, content in enumerate(
            split_text(document.content, settings.chunk_size, settings.chunk_overlap)
        ):
            chunks.append(
                EvalChunk(
                    key=f"{document.doc_id}#{index}",
                    doc_id=document.doc_id,
                    chunk_index=index,
                    content=content,
                )
            )
    return chunks


class EmbeddingCache:
    """按提供方缓存文本向量，避免每次评测重复调用本地模型。"""

    def __init__(self, provider: EmbeddingProvider):
        """按提供方标识加载独立缓存文件，防止哈希与真实向量混用。"""
        # 当前提供方，决定缓存空间与报告说明。
        self.provider = provider
        # 文本指纹到向量的映射。
        self.rows: dict[str, list[float]] = {}
        digest = hashlib.sha1(provider.identity.encode("utf-8")).hexdigest()[:12]
        self.path = CACHE_DIR / f"embeddings-{digest}.json"
        if self.path.is_file():
            try:
                self.rows = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.rows = {}

    def _key(self, text: str) -> str:
        """文本内容哈希，相同片段跨运行复用。"""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def save(self) -> None:
        """将缓存写回磁盘，失败只影响下次速度，不影响本次评测。"""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.rows, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """按 16 条一批补齐缺失向量，并保持输入顺序。"""
        missing: list[str] = []
        for text in texts:
            if self._key(text) not in self.rows and text not in missing:
                missing.append(text)
        for start in range(0, len(missing), 16):
            batch = missing[start : start + 16]
            vectors = await self.provider.embed(batch)
            for text, vector in zip(batch, vectors, strict=True):
                self.rows[self._key(text)] = vector
            self.save()
        return [self.rows[self._key(text)] for text in texts]


async def create_provider(
    settings: Settings,
    client: httpx.AsyncClient,
    mode: str,
) -> EmbeddingProvider:
    """按参数选择向量提供方；auto 优先真实配置，探测失败回退哈希。"""
    if mode == "hash":
        return HashEmbedding(settings.embedding_dim)
    provider = create_embedding(settings, client)
    if isinstance(provider, HashEmbedding):
        return provider
    try:
        async with asyncio.timeout(20):
            await provider.embed(["采购制度"])
        return provider
    except Exception as error:  # noqa: BLE001
        print(f"真实向量不可用（{type(error).__name__}），本次使用 hash-v1")
        return HashEmbedding(settings.embedding_dim)


def cosine(left: list[float], right: list[float]) -> float:
    """计算两个已归一化向量的余弦相似度。"""
    return sum(a * b for a, b in zip(left, right, strict=True))


def trigrams(text: str) -> set[str]:
    """生成与 pg_trgm 类似的三字符组，中文按字符切分。"""
    value = re.sub(r"\s+", " ", str(text or "").lower())
    padded = f"  {value} "
    return {padded[index : index + 3] for index in range(max(0, len(padded) - 2))}


def trigram_similarity(left: str, right: str) -> float:
    """用 Jaccard 系数近似 pg_trgm similarity，只用于离线评测。"""
    first, second = trigrams(left), trigrams(right)
    if not first or not second:
        return 0.0
    shared = len(first & second)
    union = len(first | second)
    return shared / union if union else 0.0


def _chunk_key(hit: dict[str, Any]) -> str:
    """从检索命中还原片段键，兼容融合后已移除 chunk_id 的结构。"""
    return f"{hit.get('document_id')}#{hit.get('chunk_index')}"


def hybrid_search(
    index: EvalIndex,
    query: str,
    query_vector: list[float],
    limit: int,
) -> list[dict[str, Any]]:
    """复现生产侧向量 + 词法候选生成与 RRF 融合。"""
    vector_rows = []
    for chunk in index.chunks:
        vector_rows.append(
            {
                "chunk_id": chunk.key,
                "document_id": chunk.doc_id,
                "filename": next(
                    (
                        document.filename
                        for document in index.documents
                        if document.doc_id == chunk.doc_id
                    ),
                    chunk.doc_id,
                ),
                "chunk_index": chunk.chunk_index,
                "content": chunk.content,
                "meta": {},
                "similarity": cosine(query_vector, chunk.embedding),
                "match": "vector",
            }
        )
    vector_hits = sorted(
        vector_rows,
        key=lambda row: row["similarity"],
        reverse=True,
    )[: max(limit * 3, 6)]
    lexical_rows = []
    for chunk in index.chunks:
        score = trigram_similarity(chunk.content, query)
        if score < TRGM_THRESHOLD:
            continue
        lexical_rows.append(
            {
                "chunk_id": chunk.key,
                "document_id": chunk.doc_id,
                "filename": next(
                    (
                        document.filename
                        for document in index.documents
                        if document.doc_id == chunk.doc_id
                    ),
                    chunk.doc_id,
                ),
                "chunk_index": chunk.chunk_index,
                "content": chunk.content,
                "meta": {},
                "similarity": score,
                "match": "lexical",
            }
        )
    lexical_hits = sorted(
        lexical_rows,
        key=lambda row: row["similarity"],
        reverse=True,
    )[: max(limit * 3, 6)]
    return _merge_hits(vector_hits, lexical_hits, limit)


def filter_candidates(hits: list[dict[str, Any]], min_similarity: float) -> list[dict[str, Any]]:
    """沿用生产阈值：向量命中用余弦阈值，词法/混合命中用词法阈值。"""
    return [
        hit
        for hit in hits
        if hit["similarity"]
        >= (min_similarity if hit.get("match") == "vector" else LEXICAL_MIN_SIMILARITY)
    ]


def resolve_relevant(index: EvalIndex, gold: list[dict[str, Any]]) -> set[str]:
    """把 gold 文档与短语标注解析为片段键集合。"""
    relevant: set[str] = set()
    for item in gold:
        doc_id = str(item.get("doc") or "")
        chunks = index.by_document.get(doc_id, [])
        if not chunks:
            raise ValueError(f"gold 指向不存在的文档：{doc_id}")
        contains = str(item.get("contains") or "").strip()
        if not contains:
            relevant.update(chunk.key for chunk in chunks)
            continue
        matched = {chunk.key for chunk in chunks if contains in chunk.content}
        if not matched:
            raise ValueError(f"gold 短语未在 {doc_id} 中找到：{contains}")
        relevant.update(matched)
    return relevant


async def rank_query(
    index: EvalIndex,
    row: dict[str, Any],
    mode: str,
    settings: Settings,
    http: httpx.AsyncClient,
    embeddings: EmbeddingCache,
    rewrite_cache: RewriteCache,
    reranker: Any,
) -> tuple[list[str], dict[str, Any]]:
    """执行一种模式的检索，返回有序片段键与调试信息。"""
    query = str(row["query"])
    history = [
        ChatMessage(role=str(item.get("role") or "user"), content=str(item.get("content") or ""))
        for item in row.get("history") or []
    ]
    rewrite_info: dict[str, Any] = {"used": False, "queries": [query], "fallback": False}
    variants = [query]
    if mode in {"rewrite", "full"}:
        result = await rewrite_cache.rewrite(query, history, http)
        variants = result.queries or [query]
        rewrite_info = {
            "used": result.used_llm,
            "queries": variants,
            "fallback": not result.used_llm,
            "error": result.error,
        }
    vectors = await embeddings.embed(variants)
    ranked_lists = [
        hybrid_search(index, variant, vector, RECALL_K)
        for variant, vector in zip(variants, vectors, strict=True)
    ]
    hits = (
        ranked_lists[0]
        if len(ranked_lists) == 1
        else merge_ranked_lists(ranked_lists, RECALL_K)
    )
    candidates = filter_candidates(hits, settings.kb_min_similarity)
    rerank_info = {"used": False, "fallback": False, "error": ""}
    if mode in {"rerank", "full"} and reranker is not None:
        ranked, reason = await rerank_hits(
            reranker,
            query,
            candidates,
            TOP_K,
            settings.rerank_timeout_seconds,
        )
        rerank_info = {"used": not bool(reason), "fallback": bool(reason), "error": reason}
    else:
        ranked = candidates[:TOP_K]
    return [_chunk_key(hit) for hit in ranked][:TOP_K], {
        "rewrite": rewrite_info,
        "rerank": rerank_info,
        "candidates": len(candidates),
    }


async def run_mode(
    mode: str,
    index: EvalIndex,
    queries: list[dict[str, Any]],
    settings: Settings,
    http: httpx.AsyncClient,
    embeddings: EmbeddingCache,
    rewrite_cache: RewriteCache,
    reranker: Any,
) -> dict[str, Any]:
    """顺序执行一组查询，返回平均指标和耗时。"""
    rankings: list[list[str]] = []
    relevant_sets: list[set[str]] = []
    per_category: dict[str, list[tuple[list[str], set[str]]]] = {}
    started = time.perf_counter()
    rewrite_fallbacks = 0
    rerank_fallbacks = 0
    for row in queries:
        relevant = resolve_relevant(index, row.get("gold") or [])
        ranked, info = await rank_query(
            index,
            row,
            mode,
            settings,
            http,
            embeddings,
            rewrite_cache,
            reranker,
        )
        rankings.append(ranked)
        relevant_sets.append(relevant)
        category = str(row.get("category") or "uncategorized")
        per_category.setdefault(category, []).append((ranked, relevant))
        rewrite_fallbacks += int(bool(info["rewrite"]["fallback"]))
        rerank_fallbacks += int(bool(info["rerank"]["fallback"]))
    metrics = evaluate_rankings(rankings, relevant_sets, ks=(3, 5))
    elapsed = time.perf_counter() - started
    category_metrics = {
        category: evaluate_rankings(
            [item[0] for item in rows],
            [item[1] for item in rows],
            ks=(3, 5),
        )
        for category, rows in per_category.items()
    }
    return {
        **metrics,
        "elapsed_seconds": round(elapsed, 2),
        "per_query_ms": round(elapsed / len(queries) * 1000, 1) if queries else 0.0,
        "rewrite_fallbacks": rewrite_fallbacks,
        "rerank_fallbacks": rerank_fallbacks,
        "categories": category_metrics,
    }


def render_report(
    results: dict[str, dict[str, Any]],
    provider_identity: str,
    chunk_count: int,
    document_count: int,
    query_count: int,
    rewrite_note: str,
    rerank_note: str,
) -> str:
    """生成可提交的 Markdown 报告，记录口径、模型和分模式指标。"""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    lines = [
        "# RAG 检索评测报告",
        "",
        f"- 运行时间：{now}",
        f"- 语料规模：{document_count} 份文档，切分为 {chunk_count} 个片段",
        f"- 查询数量：{query_count} 条",
        f"- 向量提供方：`{provider_identity}`",
        f"- 查询改写：{rewrite_note}",
        f"- 精排：{rerank_note}",
        "- 指标口径：gold 短语解析到片段；Recall@K、MRR、nDCG@5 均按查询取平均。",
        "",
        "| 模式 | Recall@3 | Recall@5 | MRR | nDCG@5 | 平均每查询毫秒 | 改写回退 | 精排回退 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mode, metrics in results.items():
        lines.append(
            f"| {mode} | {metrics['recall@3']:.4f} | {metrics['recall@5']:.4f} | "
            f"{metrics['mrr']:.4f} | {metrics['ndcg@5']:.4f} | "
            f"{metrics['per_query_ms']:.1f} | {metrics['rewrite_fallbacks']} | "
            f"{metrics['rerank_fallbacks']} |"
        )
    lines.extend(["", "## 分类指标", ""])
    categories = sorted(
        {
            category
            for metrics in results.values()
            for category in metrics.get("categories", {})
        }
    )
    if categories:
        lines.extend(
            [
                "| 模式 | 类别 | Recall@3 | Recall@5 | MRR | nDCG@5 |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for mode, metrics in results.items():
            for category in categories:
                row = metrics.get("categories", {}).get(category)
                if not row:
                    continue
                lines.append(
                    f"| {mode} | {category} | {row['recall@3']:.4f} | "
                    f"{row['recall@5']:.4f} | {row['mrr']:.4f} | {row['ndcg@5']:.4f} |"
                )
    lines.extend(
        [
            "",
            "## 口径与局限",
            "",
            "- 离线索引用精确余弦和字符三元组 Jaccard 近似 pgvector 与 pg_trgm，",
            "  召回逻辑复用同一 `_merge_hits` / `merge_ranked_lists`，但不等同于数据库执行计划。",
            "- gold 短语必须出现在目标片段；跨行短语会被切分，因此语料标注需保持单行。",
            "- 真实改写结果来自本机 OpenAI 兼容模型并缓存；"
            "未配置模型时 rewrite/full 会回退 baseline。",
            "- 精排默认读取 `tests/eval/.models/bge-reranker-base-onnx`，模型缺失时自动回退 RRF。",
            "",
        ]
    )
    return "\n".join(lines)


def evaluation_settings(base: Settings | None = None) -> Settings:
    """打开评测所需的改写与本地精排开关，保留传入的真实模型配置。"""
    return (base or get_settings()).model_copy(
        update={
            "query_rewrite_enabled": True,
            "rerank_enabled": True,
            "rerank_provider": "local",
            "rerank_model_path": str(MODEL_DIR),
        }
    )


async def run_evaluation(
    settings: Settings,
    modes: list[str],
    limit: int = 0,
    embedding_mode: str = "auto",
    refresh_rewrites: bool = False,
) -> dict[str, Any]:
    """执行检索评测并返回报告与结构化指标，供单脚本和统一入口复用。"""
    documents = load_corpus()
    queries = load_queries()
    if limit > 0:
        queries = queries[:limit]
    chunks = build_chunks(documents, settings)
    index = EvalIndex(documents, chunks)
    async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10)) as http:
        provider = await create_provider(settings, http, embedding_mode)
        embeddings = EmbeddingCache(provider)
        vectors = await embeddings.embed([chunk.content for chunk in chunks])
        for chunk, vector in zip(chunks, vectors, strict=True):
            chunk.embedding = vector
        rewrite_cache = RewriteCache(
            EVAL_DIR / "rewrite_cache.json",
            settings,
            refresh=refresh_rewrites,
        )
        reranker = create_reranker(settings, http)
        if reranker is None and any(mode in {"rerank", "full"} for mode in modes):
            print("警告：精排未启用，rerank/full 将回退 RRF 顺序")
        results: dict[str, dict[str, Any]] = {}
        for mode in modes:
            print(f"运行模式：{mode}")
            results[mode] = await run_mode(
                mode,
                index,
                queries,
                settings,
                http,
                embeddings,
                rewrite_cache,
                reranker,
            )
            print(
                f"  Recall@3={results[mode]['recall@3']:.4f} "
                f"Recall@5={results[mode]['recall@5']:.4f} "
                f"MRR={results[mode]['mrr']:.4f} "
                f"nDCG@5={results[mode]['ndcg@5']:.4f}"
            )
    uses_rewrite = any(mode in {"rewrite", "full"} for mode in modes)
    uses_rerank = any(mode in {"rerank", "full"} for mode in modes)
    if not uses_rewrite:
        rewrite_note = "本次未启用（仅运行 baseline 等单查询模式）"
    elif settings.llm_configured:
        rewrite_note = "真实模型预生成并缓存结果；缓存缺失时在线改写"
    else:
        rewrite_note = "未配置模型，rewrite/full 回退原始问题"
    if not uses_rerank:
        rerank_note = "本次未启用"
    elif reranker is not None:
        rerank_note = f"本地 CrossEncoder `{MODEL_DIR.name}`"
    else:
        rerank_note = "精排未启用或模型目录缺失，回退 RRF"
    report = render_report(
        results,
        provider.identity,
        len(chunks),
        len(documents),
        len(queries),
        rewrite_note,
        rerank_note,
    )
    return {
        "results": results,
        "report": report,
        "provider_identity": provider.identity,
        "document_count": len(documents),
        "chunk_count": len(chunks),
        "query_count": len(queries),
        "rewrite_note": rewrite_note,
        "rerank_note": rerank_note,
    }


def main() -> int:
    """解析参数、构建索引、运行四种模式并输出报告。"""
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="RAG 检索评测")
    parser.add_argument(
        "--modes",
        default="baseline,rewrite,rerank,full",
        help="逗号分隔的模式：baseline / rewrite / rerank / full",
    )
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条查询，0 表示全部")
    parser.add_argument("--embedding", choices=("auto", "hash"), default="auto")
    parser.add_argument("--no-write", action="store_true", help="只打印，不写 docs/rag-eval.md")
    parser.add_argument("--refresh-rewrites", action="store_true", help="忽略改写缓存重新生成")
    args = parser.parse_args()

    modes = [item.strip() for item in args.modes.split(",") if item.strip()]
    if not modes:
        raise SystemExit("至少选择一种评测模式")
    settings = evaluation_settings()
    print(f"语料与查询准备完成；模式 {', '.join(modes)}")
    summary = asyncio.run(
        run_evaluation(
            settings,
            modes,
            limit=args.limit,
            embedding_mode=args.embedding,
            refresh_rewrites=args.refresh_rewrites,
        )
    )
    report = summary["report"]
    print(report)
    if not args.no_write:
        target = REPO_ROOT / "docs" / "rag-eval.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(report, encoding="utf-8")
        print(f"报告已写入 {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
