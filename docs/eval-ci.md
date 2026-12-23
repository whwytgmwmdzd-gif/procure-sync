# 评测矩阵与 CI

本文说明第 2 阶段 A 的统一评测入口、真实模型回归边界和 GitHub Actions 质量门禁。
默认路径不访问外网；真实模型、真实向量和 LLM-as-Judge 都必须显式开启。

## 评测矩阵

| 层面 | 检查内容 | 数据与依赖 | 入口 | 默认门槛 |
| --- | --- | --- | --- | --- |
| Agent mock | 20 条工具序列、结果状态、确认标记、最终文本 | 确定性 mock Agent＋固定业务夹具，不连数据库 | `scripts/run_eval.py` 或统一入口 `--layers agent` | 20/20、执行错误 0 |
| 检索 | Recall@3、Recall@5、MRR、nDCG@5 与分类指标 | 42 份语料 / 49 个片段 / 80 条查询 | `scripts/rag_eval.py` 或 `--layers retrieval` | CI 用 hash-v1，四项均不低于 0.40 |
| 答案 | baseline 与 full 正确率、胜者、失败明细 | 真实 LLM 回答＋同模型 LLM-as-Judge | `scripts/rag_answer_eval.py` 或 `--layers answer` | 样本必须全部完成评判 |
| 真实 Agent | 同一 20 条夹具上的真实模型工具调用 | `AI_LLM_*`，不使用 mock 决策 | `--mode real --layers agent` | 手动回归默认最低成功率 60% |
| 真实检索/答案 | 真实向量、改写与答案正确率 | `AI_LLM_*`、可选 `AI_EMBEDDING_*` | `--mode real --layers retrieval,answer` | 只允许显式手动运行 |

`hash-v1` 只验证脚本、指标计算与阈值链路，不代表真实语义检索质量。mock 模式不会因为
本地存在模型配置而偷偷调用外网；真实模式缺少模型配置时直接返回退出码 2。

## 统一入口

```powershell
cd apps/ai

# 1. 20 条 mock 快跑，保持 20/20
.venv\Scripts\python scripts/run_eval.py --no-write

# 2. 只跑离线检索，强制 hash-v1，不访问外网
.venv\Scripts\python scripts/eval_suite.py `
  --mode mock --layers retrieval --embedding hash --retrieval-modes baseline `
  --min-recall3 0.40 --min-recall5 0.40 --min-mrr 0.40 --min-ndcg5 0.40 `
  --no-write

# 3. mock Agent + 离线检索，并写固定汇总报告
.venv\Scripts\python scripts/eval_suite.py `
  --mode mock --layers agent,retrieval --embedding hash --retrieval-modes baseline

# 4. 真实模型小样本回归（必须显式开启）
$env:AI_LLM_API_KEY="<key>"
$env:AI_LLM_BASE_URL="https://api.openai.com/v1"
$env:AI_LLM_MODEL="gpt-4o-mini"
.venv\Scripts\python scripts/eval_suite.py `
  --mode real --layers agent,retrieval,answer --limit 3 --timeout 60 `
  --embedding auto --retrieval-modes baseline,rewrite `
  --report-md docs/eval-summary.md --report-json docs/eval-summary.json
```

也可以用环境变量显式开启真实模式：`AI_EVAL_REAL=1`。`AI_EVAL_LAYERS`、`AI_EVAL_LIMIT`
与 `AI_EVAL_TIMEOUT` 可覆盖默认层面、条数和单次模型超时；密钥仍只从 `AI_LLM_*` 读取，
不会写入报告。

### 成本与超时

- `--limit` 同时限制 Agent 用例、检索查询和答案样本；真实模式未指定时默认每层 3 条。
- 每条答案样本最多调用模型 3 次：baseline 回答、full 回答、一次评判；`--timeout` 控制每次调用。
- 改写结果默认复用 `tests/eval/rewrite_cache.json`，只有 `--refresh-rewrites` 才重新调用模型。
- 检索阈值默认比较 `--metric-mode`（默认 `baseline`）；真实回归可改为 `rewrite` 或 `full`。

## Bad Case 候选回流

管理员可在 AI 运行观测页（`/ai/observability`）标记失败或点踩运行，并下载与现有
`tests/eval/cases.yaml`（Agent，顶层 `cases`）或 `tests/eval/rag_queries.yaml`（RAG，顶层 `queries`）
风格一致的候选 YAML。候选保存在 `ai.bad_cases`，附 `source_run_id`、`feedback_reasons` 与 `note`
便于回查原始运行；接口和页面**不会**自动改写正式 20 / 80 条基准集，也不会自动进入 CI。
纳入正式评测集前需人工核对并补齐 `expected_tools` / `expect`（Agent）或 `gold` / `reference_answer`
（RAG），再以独立提交合入，合入后由现有评测与 CI 阈值验证。数据模型、指标口径和导出流程见
[docs/observability.md](observability.md)。

## 汇总报告

统一入口默认写入：

- `docs/eval-summary.md`：评测矩阵、检索指标、答案正确率、阈值检查与局限。
- `docs/eval-summary.json`：同内容的机器可读版本，包含 `layers`、`checks`、`passed` 和运行参数。

CI 使用 `--no-write`，避免每次流水线改动工作区；手动真实回归写入 `apps/ai/artifacts/` 并作为
Actions Artifact 上传。详细逐用例报告仍由原脚本维护：
`docs/agent-eval.md`、`docs/rag-eval.md`、`docs/rag-answer-eval.md`。

## GitHub Actions

工作流位于 `.github/workflows/ci.yml`，在 push/PR 到 `main` 以及手动
`workflow_dispatch` 时触发。

| Job | 内容 |
| --- | --- |
| `ai` | Python 3.11；ruff、pytest、20 条 mock 评估、hash-v1 离线检索与阈值 |
| `web` | Node 22.13 + pnpm 11.27.1；`vue-tsc --noEmit` 与 Vite 生产构建 |
| `api` | Node 22.13 + pnpm；`tsc --noEmit`、`prisma generate` 与 Nest 生产构建 |
| `compose` | 主栈、n8n 本地栈、n8n 服务器栈 `docker compose config --quiet` |
| `real-model-eval` | 仅手动勾选 `run_real_eval` 时运行；默认 3 条/层，上传 Markdown/JSON |

真实回归需要仓库 Secret：

- 必填 `AI_LLM_API_KEY`；缺失时任务明确失败，不会静默跳过。
- 可选 `AI_LLM_BASE_URL`、`AI_LLM_MODEL`，用于非默认 OpenAI 兼容网关。
- 可选 `AI_EMBEDDING_BASE_URL`、`AI_EMBEDDING_API_KEY`、`AI_EMBEDDING_MODEL`；
  未配置时向量回退 hash-v1，并在报告中标注。

真实回归默认不进 push/PR，避免产生不可控的模型费用和外网依赖。失败日志与报告只包含
指标、用例编号和错误摘要，不输出密钥或完整请求头。

## 本地验证结果

验证环境：Windows，Python 3.11 虚拟环境，Node 25 本地工具链；未停止或重启运行中的服务。

| 项目 | 结果 |
| --- | --- |
| `ruff check .` | 通过 |
| `pytest -q` | `108 passed, 7 skipped` |
| 20 条 mock 评估 | `20/20`，成功率 100% |
| hash-v1 检索 baseline | R@3 0.4313、R@5 0.4313、MRR 0.4313、nDCG@5 0.4281 |
| Web 类型检查与生产构建 | 通过，保留既有 >500 kB chunk 警告 |
| API `tsc --noEmit` 与 `nest build` | 通过 |
| API `prisma generate` | 本机因运行中服务锁定 Windows 引擎 DLL 报 EPERM；临时输出目录生成通过，CI 全新环境执行完整命令 |
| Compose 三套配置 | 通过 |

### GitHub Actions 实跑

- 运行 `51218705374`，HEAD `010beb5`，事件 `push`，总状态 `success`。
- `AI lint、测试与离线评测`、`Web 类型检查与生产构建`、`API 类型检查与生产构建`、
  `Docker Compose 配置校验` 全部通过；`真实模型回归（手动）` 按设计跳过。
- 首轮实跑发现并修复了三个 CI 环境问题：pnpm 11.27.1 需要 Node ≥22.13、
  API 类型检查前必须先生成 Prisma Client、缺少可选精排依赖时应在导入 numpy 前回退 RRF。

## 局限

- 离线 hash 指标只适合回归脚本与阈值机制，不能用于比较模型或宣布检索效果提升。
- 真实 Agent 评估仍使用固定业务夹具；模型输出存在波动，小样本成功率只作趋势参考。
- 答案评测由同一模型回答并评判，存在自偏好和位置偏差；未做人工终审与统计显著性检验。
- CI 不启动 PostgreSQL、API、AI、Web 与 n8n 服务，不覆盖真实数据库迁移、浏览器链路和外部模型稳定性。
- GitHub Actions 需要仓库实际启用；若组织策略禁用 Actions 或当前账号无权限，工作流不会产生运行记录。
