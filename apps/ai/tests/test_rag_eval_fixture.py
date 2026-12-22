"""评测语料、gold 标注与内存检索的可复现性检查。"""

import importlib.util
from pathlib import Path

from app.config import Settings

AI_ROOT = Path(__file__).resolve().parents[1]


def _load_script():
    """按文件路径加载评测脚本，避免依赖 scripts 成为 Python 包。"""
    path = AI_ROOT / "scripts" / "rag_eval.py"
    spec = importlib.util.spec_from_file_location("rag_eval_script", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_corpus_and_gold_labels_cover_all_queries():
    """42 份文档与 80 条查询的 gold 短语都能解析到片段。"""
    module = _load_script()
    documents = module.load_corpus()
    queries = module.load_queries()
    chunks = module.build_chunks(documents, Settings())
    index = module.EvalIndex(documents, chunks)
    assert len(documents) == 42
    assert len(queries) == 80
    categories = {str(row.get("category")) for row in queries}
    assert categories == {"single_turn", "keyword", "multi_turn", "cross_doc"}
    for row in queries:
        relevant = module.resolve_relevant(index, row.get("gold") or [])
        assert relevant, row["id"]


def test_hybrid_search_prefers_semantic_vector_match():
    """内存索引用余弦相似度排序，并返回可解析的片段键。"""
    module = _load_script()
    documents = [
        module.EvalDocument("d01", "a.md", "履约保证金按合同金额5%收取"),
        module.EvalDocument("d02", "b.md", "评标委员会由五人组成"),
    ]
    chunks = [
        module.EvalChunk("d01#0", "d01", 0, documents[0].content, [1.0, 0.0]),
        module.EvalChunk("d02#0", "d02", 0, documents[1].content, [0.0, 1.0]),
    ]
    index = module.EvalIndex(documents, chunks)
    hits = module.hybrid_search(index, "保证金", [1.0, 0.0], 2)
    assert module._chunk_key(hits[0]) == "d01#0"
    assert hits[0]["similarity"] > hits[1]["similarity"]
