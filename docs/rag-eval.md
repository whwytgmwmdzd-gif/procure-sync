# RAG 检索评测报告

- 运行时间：2026-12-22T17:47:42+08:00
- 语料规模：42 份文档，切分为 49 个片段
- 查询数量：80 条
- 向量提供方：`openai:http://127.0.0.1:11434/v1:bge-m3-cpu:1024`
- 查询改写：真实模型预生成并缓存结果；缓存缺失时在线改写
- 精排：本地 CrossEncoder `bge-reranker-base-onnx`
- 指标口径：gold 短语解析到片段；Recall@K、MRR、nDCG@5 均按查询取平均。

| 模式 | Recall@3 | Recall@5 | MRR | nDCG@5 | 平均每查询毫秒 | 改写回退 | 精排回退 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | 0.9375 | 0.9563 | 0.9213 | 0.9234 | 7.1 | 0 | 0 |
| rewrite | 0.9437 | 0.9625 | 0.9587 | 0.9441 | 19.9 | 0 | 0 |
| rerank | 0.9500 | 0.9688 | 0.9479 | 0.9455 | 3690.9 | 0 | 0 |
| full | 0.9750 | 0.9938 | 0.9490 | 0.9540 | 3777.8 | 0 | 0 |

## 分类指标

| 模式 | 类别 | Recall@3 | Recall@5 | MRR | nDCG@5 |
| --- | --- | --- | --- | --- | --- |
| baseline | cross_doc | 0.9000 | 0.9500 | 1.0000 | 0.9330 |
| baseline | keyword | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| baseline | multi_turn | 0.7333 | 0.8000 | 0.6467 | 0.6853 |
| baseline | single_turn | 1.0000 | 1.0000 | 0.9750 | 0.9815 |
| rewrite | cross_doc | 0.7500 | 0.8000 | 1.0000 | 0.8250 |
| rewrite | keyword | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| rewrite | multi_turn | 0.8667 | 0.9333 | 0.8467 | 0.8679 |
| rewrite | single_turn | 1.0000 | 1.0000 | 0.9750 | 0.9815 |
| rerank | cross_doc | 0.8000 | 0.9500 | 0.9333 | 0.8751 |
| rerank | keyword | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| rerank | multi_turn | 0.8667 | 0.8667 | 0.8000 | 0.8175 |
| rerank | single_turn | 1.0000 | 1.0000 | 0.9875 | 0.9908 |
| full | cross_doc | 0.9000 | 0.9500 | 0.9333 | 0.8863 |
| full | keyword | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| full | multi_turn | 0.9333 | 1.0000 | 0.8056 | 0.8549 |
| full | single_turn | 1.0000 | 1.0000 | 0.9875 | 0.9908 |

## 口径与局限

- 离线索引用精确余弦和字符三元组 Jaccard 近似 pgvector 与 pg_trgm，
  召回逻辑复用同一 `_merge_hits` / `merge_ranked_lists`，但不等同于数据库执行计划。
- gold 短语必须出现在目标片段；跨行短语会被切分，因此语料标注需保持单行。
- 真实改写结果来自本机 OpenAI 兼容模型并缓存；未配置模型时 rewrite/full 会回退 baseline。
- 精排默认读取 `tests/eval/.models/bge-reranker-base-onnx`，模型缺失时自动回退 RRF。
