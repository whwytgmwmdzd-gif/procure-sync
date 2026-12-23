# RAG 检索升级：查询改写、精排与评测

本文记录第 1 阶段 A 的检索增强实现、开关、指标口径和实测结果。改造保持现有
`POST /api/ai/chat` 的 SSE 事件、工具确认链路、`AI_KB_TOP_K` / `AI_KB_MIN_SIMILARITY`
阈值语义与 `/api/ai/search` 返回结构不变，查询改写和精排均为可选增强，默认关闭。

## 架构

```text
POST /api/ai/chat
  └─ retrieve_sources(query, history)
       ├─ 查询改写（可选）
       │    ├─ 结合最近 4 条历史做指代消解
       │    └─ 生成 2~3 条检索式，去重并限长
       ├─ 逐条混合召回
       │    ├─ pgvector 余弦召回
       │    ├─ pg_trgm 词法召回（扩展不可用时自动退化）
       │    └─ 每条检索式内部先做 RRF，再跨检索式做一次 RRF
       ├─ 阈值过滤
       │    ├─ 向量命中：AI_KB_MIN_SIMILARITY（默认 0.45）
       │    └─ 词法/混合命中：LEXICAL_MIN_SIMILARITY（0.15）
       ├─ 精排（可选）
       │    ├─ 前 AI_RERANK_CANDIDATES（默认 20）条送入 provider
       │    └─ 取 Top K（默认 AI_KB_TOP_K=3）
       └─ 按 MAX_CONTEXT_CHARS=6000 截断，生成 [K1]… 提示词与 sources 事件
```

失败边界：

- 改写开关关闭、未配置 `AI_LLM_API_KEY`、超时、HTTP 异常或输出不是合法 JSON：静默使用原始 query。
- 精排开关关闭、provider 未配置、模型目录缺失、超时或接口异常：回退粗排 RRF 前 Top K，并写 `WARNING` 日志。
- 以上回退都不改变 SSE 事件名、`tool_result.confirmation`、`sources` 字段和现有返回结构。

## 查询改写

实现位于 `apps/ai/app/services/query_rewrite.py`，复用现有 `ChatAdapter.complete_chat`，
不新增模型 SDK 或密钥配置。

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `AI_QUERY_REWRITE_ENABLED` | `false` | 总开关；关闭时只调用一次原始混合检索 |
| `AI_QUERY_REWRITE_TIMEOUT_SECONDS` | `12` | 改写独立超时，超时即回退 |
| `AI_QUERY_REWRITE_MAX_QUERIES` | `3` | 去重后最多使用的检索式数量 |
| `AI_QUERY_REWRITE_HISTORY_MESSAGES` | `4` | 多轮指代消解使用的最近消息条数 |

模型输出必须是：

```json
{"resolved_query": "消解指代后的独立问题", "queries": ["检索式1", "检索式2"]}
```

解析器使用 `JSONDecoder.raw_decode` 取首个完整对象，容忍 Markdown 代码围栏、前后解释和
额外 JSON 对象；随后做空白压缩、长度截断（200 字符）和去重。任何一步失败都返回
`queries=[原始问题]`，并在日志中记录 `original`、异常类型与耗时。

## 精排

实现位于 `apps/ai/app/services/rerank.py`，提供 `Reranker` 协议和两种真实提供方：

| provider | 协议 | 说明 |
| --- | --- | --- |
| `http` | SiliconFlow / TEI `/rerank` | 先发 `documents` 字段，422/400 时自动改用 TEI `texts` 字段重试 |
| `local` | ONNX CrossEncoder | 惰性加载 tokenizer 与 `model_int8.onnx`，在 `asyncio.to_thread` 中批量推理 |

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `AI_RERANK_ENABLED` | `false` | 总开关；关闭时完全沿用 RRF 顺序 |
| `AI_RERANK_PROVIDER` | `none` | `http` / `local` / `none` |
| `AI_RERANK_CANDIDATES` | `20` | 粗排送入精排的候选数 |
| `AI_RERANK_TIMEOUT_SECONDS` | `15` | 精排独立超时；应与 `AI_AGENT_TIMEOUT_SECONDS=30` 的总预算协调 |
| `AI_RERANK_BATCH_SIZE` | `8` | 本地推理批大小 |
| `AI_RERANK_MAX_LENGTH` | `512` | 本地推理最大输入长度 |

HTTP 精排兼容 `results[].relevance_score`、`results[].score`、`[[index, score]]` 和
`{"index": score}` 四种响应；缺少分值的候选保持粗排顺序追加。精排分只写入内部字段
`rerank_score`，不下发到 `/api/ai/search` 或 `sources`，避免改变公开结构。

本地模型目录需要包含 tokenizer 配置与 `onnx/model_int8.onnx`（或
`model_quantized.onnx` / `model.onnx`）。仓库不提交权重；评测使用
`Xenova/bge-reranker-base` 的 INT8 ONNX 导出（权重来自 BAAI/bge-reranker-base），
放在 `apps/ai/tests/eval/.models/`（已加入 `.gitignore`）。

```powershell
cd apps/ai
.venv\Scripts\python -m pip install -e ".[rerank]"
# 权重下载示例，需能访问 HuggingFace
.venv\Scripts\huggingface-cli download Xenova/bge-reranker-base `
  --local-dir tests/eval/.models/bge-reranker-base-onnx `
  --include "*.json" "*.model" "onnx/model_int8.onnx"
```

## 评测集

评测文件位于 `apps/ai/tests/eval/`：

| 文件 | 内容 |
| --- | --- |
| `corpus.yaml` | 36 份新增中文采购制度文档 + 现有 6 份知识库文档，共 42 份；带版本、生效时间、部门、类别元数据 |
| `rag_queries.yaml` | 80 条查询，含 `gold.doc` 与 `gold.contains` 标注；46 条附参考要点 |
| `rewrite_cache.json` | 真实模型改写结果缓存，使 rewrite/full 离线可复现 |
| `rag_eval.py` / `rag_answer_eval.py` | 检索指标与答案正确率脚本 |

查询分布：单轮语义 40 条、关键词/型号 15 条、多轮指代 15 条、跨文档 10 条。
`gold.contains` 在评测时解析到包含该短语的片段；未提供短语时整篇文档片段都算相关。
全部标注在 `test_rag_eval_fixture.py` 中断言语料校验。

## 指标口径

- Recall@K：`|topK ∩ gold| / |gold|`，K 取 3 和 5。
- MRR：首个相关片段排名倒数，未命中为 0。
- nDCG@5：二值增益，按 `1/log2(rank+1)` 折损，以理想排序归一化。
- 四种模式：
  - `baseline`：原始 query 单次混合检索 + RRF。
  - `rewrite`：改写后多检索式混合召回 + 跨查询 RRF。
  - `rerank`：原始 query 召回前 20 条后精排。
  - `full`：改写 + 多查询 RRF + 精排。
- 评测统一先召回 20 条，再按 Top 5 计算指标；Recall@3 取前 3 条。
- 离线索引使用精确余弦和字符三元组 Jaccard 近似 pgvector / pg_trgm，复用同一
  `_merge_hits` 与 `merge_ranked_lists`；不等同于数据库执行计划。

## 实测检索指标

运行环境：Windows 本机；向量 `bge-m3-cpu`（1024 维，Ollama）；改写模型
`custom/mimo-v2.6-flash`（真实调用后缓存）；精排
`Xenova/bge-reranker-base` INT8 ONNX。语料 42 份 / 49 个片段 / 80 条查询。

| 模式 | Recall@3 | Recall@5 | MRR | nDCG@5 | 平均每查询毫秒 |
| --- | --- | --- | --- | --- | --- |
| baseline | 0.9375 | 0.9563 | 0.9213 | 0.9234 | 7.1 |
| rewrite | 0.9437 | 0.9625 | **0.9587** | 0.9441 | 19.9 |
| rerank | 0.9500 | 0.9688 | 0.9479 | 0.9455 | 3690.9 |
| full | **0.9750** | **0.9938** | 0.9490 | **0.9540** | 3777.8 |

说明：

- baseline/rewrite 的耗时是向量与改写结果均已缓存后的检索耗时；首次在线生成 80 条改写
  约需 3~8 秒/条，不能把 19.9 毫秒理解为生产端到端延迟。
- rerank/full 的 3.7~3.8 秒/条包含本地 CPU CrossEncoder 对 20 条候选的推理，是本机
  INT8 ONNX 的实测值；HTTP 精排的延迟取决于外部服务。
- full 相比 baseline：Recall@3 +3.75 个百分点、Recall@5 +3.75 个百分点、
  nDCG@5 +3.06 个百分点；MRR 略低于 rewrite-only（0.9490 对 0.9587），因为精排
  把部分已命中的片段从第 1 位调整到第 2 位，但把更多 gold 拉进了 Top 3/5。

分类观察：

| 类别 | baseline R@3 | full R@3 | 说明 |
| --- | --- | --- | --- |
| 多轮指代 | 0.7333 | 0.9333 | 指代消解是主要收益来源；rewrite-only 已达 0.8667 |
| 跨文档 | 0.9000 | 0.9000 | rewrite-only 降到 0.7500，出现多查询稀释；rerank/full 恢复到 0.90 |
| 单轮语义 | 1.0000 | 1.0000 | bge-m3 基线已饱和 |
| 关键词/型号 | 1.0000 | 1.0000 | 本评测集关键词区分度高，基线已饱和 |

完整逐类指标和复现记录见 `docs/rag-eval.md`。

## 答案正确率

答案评测使用 `scripts/rag_answer_eval.py`：同一真实模型分别基于 baseline 与 full 的
Top 3 上下文回答 20 条带参考要点的问答对，再由同一模型做 LLM-as-Judge，输出两版是否
正确、胜者和理由。A 固定为 baseline、B 固定为 full，存在自偏好与位置偏差。

本次实际完成 23/24 条（q052 评判调用超时，未计入正确率）。回答与评判均使用
`custom/mimo-v2.6-flash`，A 固定 baseline、B 固定 full。

| 模式 | 正确数 | 正确率 |
| --- | --- | --- |
| baseline | 20/23 | 87.0% |
| full | 21/23 | 91.3% |

| 对比结果 | 数量 |
| --- | --- |
| full 更好 | 8 |
| baseline 更好 | 2 |
| 平局 | 13 |

逐题判断显示：full 的收益主要集中在需要跨文档合并审批层级、以及多轮指代需要先消解的
问题（如 q050、q064、q067）；baseline 在 q061 的四部门会签和 q006 的条款位置上更完整。
完整逐题理由见 `docs/rag-answer-eval.md`。

## 复现

```powershell
cd apps/ai
# 离线基础评测（强制哈希向量，不需要任何外部模型）
.venv\Scripts\python scripts/rag_eval.py --embedding hash --modes baseline,rewrite,rerank,full --no-write

# 本机真实向量 + 真实改写缓存 + 本地精排
.venv\Scripts\python scripts/rag_eval.py --embedding auto

# 重新生成改写缓存（需要 AI_LLM_* 配置）
.venv\Scripts\python scripts/rag_eval.py --refresh-rewrites --modes rewrite --no-write

# 答案正确率（需要 AI_LLM_* 配置与本地精排模型）
.venv\Scripts\python scripts/rag_answer_eval.py --limit 20
```

`--embedding hash` 已实测可离线跑通 baseline 全流程；`hash-v1` 只验证脚本与指标计算，
baseline 的 Recall@3 为 0.4313、Recall@5 为 0.4313、MRR 为 0.4313、nDCG@5 为 0.4281，
不代表真实语义检索质量。上表主结果使用本机 `bge-m3-cpu`，首次运行会写入
`tests/eval/.cache/`，之后可离线复用。

## 统一入口与 CI

`scripts/eval_suite.py` 复用同一套 Agent、检索和答案评测，支持按 `agent`、`retrieval`、
`answer` 层面运行，并把 20/20 mock、Recall@3/5、MRR、nDCG@5、答案正确率和阈值检查汇总到
`docs/eval-summary.md` 与 `docs/eval-summary.json`。mock 固定使用 hash-v1；真实模型通过
`--mode real` 或 `AI_EVAL_REAL=1` 显式开启，未配置 `AI_LLM_*` 时返回非零退出码。

GitHub Actions 在 push/PR 到 `main` 时运行 ruff、pytest、20 条 mock 评估、离线 hash 检索、
Web/API 构建与 Compose 配置校验；真实模型回归只允许 `workflow_dispatch` 手动触发并配置
Secret。评测矩阵、命令、成本控制与 CI job 详见 [docs/eval-ci.md](./eval-ci.md)。

## 局限与未完成

- `pg_trgm` 在部分 PostgreSQL 实例上不可用，生产词法通道会退化为纯向量；评测中的
  Jaccard 只是近似，不代表真实执行计划。
- 改写使用本机 OpenAI 兼容模型，耗时约 3~8 秒；生产使用云端模型时应按额度与延迟调整
  `AI_QUERY_REWRITE_TIMEOUT_SECONDS`，并关注每轮对话的额外 token 成本。
- 精排默认关闭，未在真实高并发和低端 CPU 上做压力测试；20 条候选的单次本地推理延迟
  随 CPU 性能波动。
- 评测语料为制度文档 fixture，未覆盖真实业务单据、扫描件和多语言混合场景；gold 以
  片段短语标注，长文档切分边界可能影响单条召回。
- 答案评测只有 20 条样本，且回答与评判使用同一模型；未做多模型交叉评判、人工终审和
  统计显著性检验。
- 查询改写与精排均未接入 n8n 分支；n8n 仍使用自身工作流的检索与 Agent。
