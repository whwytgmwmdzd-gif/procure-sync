# 评测汇总

- 运行时间：2026-12-23T09:33:15+08:00
- 提交：`010beb5`
- 模式：`mock`；层面：`agent, retrieval`
- 限制：每层最多 `0` 条（0 表示全部）；单次模型超时 `45.0s`
- 总状态：通过；耗时 `2.01s`

## 评测矩阵

| 层面 | 样本 | 通过 / 完成 | 关键结果 | 状态 |
| --- | --- | --- | --- | --- |
| Agent | 20 | 20 | 成功率 100.0%；执行错误 0 | 通过 |
| 检索 | 80 | baseline | R@3 0.4313；R@5 0.4313；MRR 0.4313；nDCG@5 0.4281 | 通过 |

## 检索指标

- 向量提供方：`hash-v1:1024`
- 语料：42 份文档 / 49 个片段
- 改写：本次未启用（仅运行 baseline 等单查询模式）
- 精排：本次未启用

| 模式 | Recall@3 | Recall@5 | MRR | nDCG@5 | 每查询毫秒 |
| --- | --- | --- | --- | --- | --- |
| baseline | 0.4313 | 0.4313 | 0.4313 | 0.4281 | 6.6 |

## 阈值检查

| 层面 | 检查 | 实际 | 条件 | 结果 |
| --- | --- | --- | --- | --- |
| agent | 用例数 | 20 | >= 1 | 通过 |
| agent | 成功率 | 100.0000 | >= 100.0000 | 通过 |
| agent | 执行错误 | 0 | <= 0 | 通过 |
| retrieval | 查询数 | 80 | >= 1 | 通过 |
| retrieval | baseline 指标存在 | True | == True | 通过 |
| retrieval | recall@3 | 0.4313 | >= 0.0000 | 通过 |
| retrieval | recall@3 阈值 | 0.4313 | >= 0.4000 | 通过 |
| retrieval | recall@5 | 0.4313 | >= 0.0000 | 通过 |
| retrieval | recall@5 阈值 | 0.4313 | >= 0.4000 | 通过 |
| retrieval | mrr | 0.4313 | >= 0.0000 | 通过 |
| retrieval | mrr 阈值 | 0.4313 | >= 0.4000 | 通过 |
| retrieval | ndcg@5 | 0.4281 | >= 0.0000 | 通过 |
| retrieval | ndcg@5 阈值 | 0.4281 | >= 0.4000 | 通过 |

## 报告与局限

- 详细 Agent 报告：`docs/agent-eval.md`；检索报告：`docs/rag-eval.md`；答案报告：`docs/rag-answer-eval.md`。
- 本汇总 JSON：`docs/eval-summary.json`；固定 Markdown：`docs/eval-summary.md`。
- mock 模式使用确定性 Agent 与固定业务夹具；hash-v1 只验证脚本和指标链路，不代表真实语义检索质量。
- 真实模式依赖显式 `AI_LLM_*` 配置，答案评测包含回答与评判调用；请用 `--limit`、`--timeout` 控制条数、成本和超时。
- LLM-as-Judge 与回答模型相同，存在自偏好与位置偏差，不能替代业务专家验收。
