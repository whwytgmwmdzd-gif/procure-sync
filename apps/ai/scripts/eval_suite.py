"""统一评测入口：Agent mock、检索指标、答案正确率与真实模型回归。

默认只运行确定性 mock，不访问外网；真实模型必须通过 ``--mode real`` 或
``AI_EVAL_REAL=1`` 显式开启，并复用现有 ``AI_LLM_*`` 配置。汇总报告固定写入
``docs/eval-summary.md`` 与 ``docs/eval-summary.json``，CI 使用 ``--no-write``。
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

# 脚本直接从源码目录导入，评估无需安装服务包。
AI_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = AI_ROOT.parents[1]
SCRIPTS_DIR = AI_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(AI_ROOT))

import rag_answer_eval  # noqa: E402
import rag_eval  # noqa: E402
import run_eval  # noqa: E402

from app.config import Settings, get_settings  # noqa: E402

# 汇总报告按文档约定写入固定路径，便于 README 与 CI 说明直接引用。
DEFAULT_REPORT_MD = REPO_ROOT / "docs" / "eval-summary.md"
DEFAULT_REPORT_JSON = REPO_ROOT / "docs" / "eval-summary.json"
# 支持的评测层面；answer 必须与真实模型一起显式运行。
LAYER_NAMES = ("agent", "retrieval", "answer")
# 检索模式白名单，防止拼写错误被当作新指标静默通过。
RETRIEVAL_MODES = ("baseline", "rewrite", "rerank", "full")
# 检索阈值固定比较这四个核心指标。
RETRIEVAL_METRICS = ("recall@3", "recall@5", "mrr", "ndcg@5")


def env_flag(name: str) -> bool:
    """把常见环境变量真值统一识别为布尔开关。"""
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def git_commit() -> str:
    """读取当前短提交号；CI 或浅克隆失败时退回 GitHub SHA。"""
    try:
        result = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return os.getenv("GITHUB_SHA", "")[:7]


def parse_layers(raw: str) -> list[str]:
    """解析并校验逗号分隔的层面列表，保持用户输入顺序。"""
    layers = [item.strip() for item in raw.split(",") if item.strip()]
    if not layers:
        raise ValueError("至少选择一个评测层面")
    unknown = [item for item in layers if item not in LAYER_NAMES]
    if unknown:
        raise ValueError(f"未知评测层面：{', '.join(unknown)}")
    return list(dict.fromkeys(layers))


def parse_retrieval_modes(raw: str) -> list[str]:
    """解析检索模式，拒绝空列表和未知模式。"""
    modes = [item.strip() for item in raw.split(",") if item.strip()]
    if not modes:
        raise ValueError("至少选择一种检索模式")
    unknown = [item for item in modes if item not in RETRIEVAL_MODES]
    if unknown:
        raise ValueError(f"未知检索模式：{', '.join(unknown)}")
    return list(dict.fromkeys(modes))


def make_check(
    layer: str,
    name: str,
    actual: Any,
    comparison: str,
    threshold: Any,
    passed: bool | None = None,
) -> dict[str, Any]:
    """构造统一阈值检查项；未显式传入结论时按比较符自动判断。"""
    if passed is None:
        if actual is None:
            passed = False
        elif comparison == ">=":
            passed = actual >= threshold
        elif comparison == "<=":
            passed = actual <= threshold
        elif comparison == "==":
            passed = actual == threshold
        elif comparison == ">":
            passed = actual > threshold
        else:
            raise ValueError(f"不支持的比较符：{comparison}")
    return {
        "layer": layer,
        "name": name,
        "actual": actual,
        "comparison": comparison,
        "threshold": threshold,
        "passed": bool(passed),
    }


def build_checks(
    layers: dict[str, dict[str, Any]],
    thresholds: dict[str, Any],
) -> list[dict[str, Any]]:
    """按层面汇总硬性检查，模型失败或样本为空都会明确判失败。"""
    checks: list[dict[str, Any]] = []
    agent = layers.get("agent")
    if agent is not None:
        checks.append(make_check("agent", "用例数", agent["case_count"], ">=", 1))
        minimum_rate = thresholds.get("agent_success_rate")
        if minimum_rate is not None:
            checks.append(
                make_check(
                    "agent",
                    "成功率",
                    agent["success_rate"],
                    ">=",
                    minimum_rate,
                )
            )
        checks.append(
            make_check(
                "agent",
                "执行错误",
                agent["execution_error_count"],
                "<=",
                0,
            )
        )

    retrieval = layers.get("retrieval")
    if retrieval is not None:
        checks.append(
            make_check("retrieval", "查询数", retrieval["query_count"], ">=", 1)
        )
        metric_mode = retrieval["metric_mode"]
        metrics = retrieval["modes"].get(metric_mode)
        checks.append(
            make_check(
                "retrieval",
                f"{metric_mode} 指标存在",
                metrics is not None,
                "==",
                True,
            )
        )
        if metrics is not None:
            for metric in RETRIEVAL_METRICS:
                actual = metrics.get(metric)
                checks.append(
                    make_check(
                        "retrieval",
                        metric,
                        actual,
                        ">=",
                        0.0,
                        passed=actual is not None,
                    )
                )
                minimum = (thresholds.get("retrieval") or {}).get(metric)
                if minimum is not None:
                    checks.append(
                        make_check(
                            "retrieval",
                            f"{metric} 阈值",
                            actual,
                            ">=",
                            minimum,
                        )
                    )

    answer = layers.get("answer")
    if answer is not None:
        checks.append(make_check("answer", "样本数", answer["sample_count"], ">=", 1))
        checks.append(
            make_check(
                "answer",
                "完成评判",
                answer["completed"],
                "==",
                answer["sample_count"],
            )
        )
        checks.append(
            make_check("answer", "调用失败", answer["failure_count"], "<=", 0)
        )
        baseline_minimum = thresholds.get("answer_baseline_rate")
        if baseline_minimum is not None:
            checks.append(
                make_check(
                    "answer",
                    "baseline 正确率",
                    answer["baseline_accuracy"],
                    ">=",
                    baseline_minimum,
                )
            )
        full_minimum = thresholds.get("answer_full_rate")
        if full_minimum is not None:
            checks.append(
                make_check(
                    "answer",
                    "full 正确率",
                    answer["full_accuracy"],
                    ">=",
                    full_minimum,
                )
            )
    return checks


def layer_passed(layer: str, checks: list[dict[str, Any]]) -> bool:
    """某一层没有检查项时视为未执行成功，避免空层被误报通过。"""
    related = [item for item in checks if item["layer"] == layer]
    return bool(related) and all(item["passed"] for item in related)


def summarize_agent(results: list[dict[str, Any]]) -> dict[str, Any]:
    """把逐用例结果压缩成汇总指标，并保留失败编号和错误摘要。"""
    passed = sum(1 for item in results if item.get("passed"))
    execution_errors = [
        str(error)
        for item in results
        for error in item.get("execution_errors", [])
    ]
    return {
        "case_count": len(results),
        "passed": passed,
        "success_rate": round(passed / len(results) * 100, 1) if results else 0.0,
        "execution_error_count": len(execution_errors),
        "execution_errors": execution_errors[:10],
        "failures": [
            {
                "id": item.get("id", ""),
                "failed_checks": item.get("failed_checks", []),
                "final_text": str(item.get("final_text", ""))[:120],
            }
            for item in results
            if not item.get("passed")
        ],
    }


async def run_agent_layer(
    settings: Settings,
    limit: int,
    real: bool,
) -> dict[str, Any]:
    """运行 20 条 mock 用例；真实模式下复用同一夹具但调用已配置模型。"""
    case_file = AI_ROOT / "tests" / "eval" / "cases.yaml"
    cases = list(
        yaml.safe_load(case_file.read_text(encoding="utf-8"))["cases"]
    )
    if limit > 0:
        cases = cases[:limit]
    base_settings = settings if real else None
    results: list[dict[str, Any]] = []
    for index, case in enumerate(cases, start=1):
        print(f"Agent 评估 {index}/{len(cases)}：{case['id']}")
        try:
            results.append(await run_eval.run_case(case, base_settings))
        except Exception as error:  # noqa: BLE001
            message = f"{type(error).__name__}: {error}"
            print(f"  执行失败：{message}")
            results.append(
                {
                    "id": case["id"],
                    "passed": False,
                    "failed_checks": ["执行异常"],
                    "execution_errors": [message],
                    "final_text": message[:300],
                }
            )
    return summarize_agent(results)


async def run_retrieval_layer(
    settings: Settings,
    modes: list[str],
    metric_mode: str,
    limit: int,
    embedding_mode: str,
    refresh_rewrites: bool,
) -> dict[str, Any]:
    """运行离线或真实向量检索，返回指标、口径与逐模式汇总。"""
    summary = await rag_eval.run_evaluation(
        settings,
        modes,
        limit=limit,
        embedding_mode=embedding_mode,
        refresh_rewrites=refresh_rewrites,
    )
    return {
        "document_count": summary["document_count"],
        "chunk_count": summary["chunk_count"],
        "query_count": summary["query_count"],
        "provider_identity": summary["provider_identity"],
        "rewrite_note": summary["rewrite_note"],
        "rerank_note": summary["rerank_note"],
        "metric_mode": metric_mode,
        "modes": summary["results"],
    }


async def run_answer_layer(
    settings: Settings,
    limit: int,
    embedding_mode: str,
    timeout_seconds: float,
) -> dict[str, Any]:
    """运行 LLM-as-Judge 答案评测，并把失败明确汇总到门槛检查。"""
    summary = await rag_answer_eval.run_evaluation(
        settings,
        limit=limit,
        embedding_mode=embedding_mode,
        timeout_seconds=timeout_seconds,
    )
    rows = summary["rows"]
    completed = [row for row in rows if row.get("judgement")]
    baseline_correct = sum(
        1 for row in completed if row["judgement"]["baseline_correct"]
    )
    full_correct = sum(1 for row in completed if row["judgement"]["full_correct"])
    return {
        "sample_count": len(rows),
        "completed": len(completed),
        "failure_count": len(summary["errors"]),
        "baseline_correct": baseline_correct,
        "full_correct": full_correct,
        "baseline_accuracy": round(
            baseline_correct / len(completed) * 100, 1
        )
        if completed
        else 0.0,
        "full_accuracy": round(full_correct / len(completed) * 100, 1)
        if completed
        else 0.0,
        "provider_identity": summary["provider_identity"],
        "errors": summary["errors"][:10],
    }


def render_markdown(summary: dict[str, Any]) -> str:
    """生成便于文档引用的 Markdown 汇总，失败项与阈值直接展开。"""
    options = summary["options"]
    checks = summary["checks"]
    layers = summary["layers"]
    lines = [
        "# 评测汇总",
        "",
        f"- 运行时间：{summary['generated_at']}",
        f"- 提交：`{summary['git_commit'] or 'unknown'}`",
        f"- 模式：`{summary['mode']}`；层面：`{', '.join(options['layers'])}`",
        f"- 限制：每层最多 `{options['limit']}` 条（0 表示全部）；"
        f"单次模型超时 `{options['timeout_seconds']}s`",
        f"- 总状态：{'通过' if summary['passed'] else '失败'}；"
        f"耗时 `{summary['duration_seconds']}s`",
        "",
        "## 评测矩阵",
        "",
        "| 层面 | 样本 | 通过 / 完成 | 关键结果 | 状态 |",
        "| --- | --- | --- | --- | --- |",
    ]
    agent = layers.get("agent")
    if agent is not None:
        lines.append(
            f"| Agent | {agent['case_count']} | {agent['passed']} | "
            f"成功率 {agent['success_rate']:.1f}%；"
            f"执行错误 {agent['execution_error_count']} | "
            f"{'通过' if layer_passed('agent', checks) else '失败'} |"
        )
    retrieval = layers.get("retrieval")
    if retrieval is not None:
        metrics = retrieval["modes"].get(retrieval["metric_mode"], {})
        lines.append(
            f"| 检索 | {retrieval['query_count']} | {retrieval['metric_mode']} | "
            f"R@3 {metrics.get('recall@3', 0):.4f}；"
            f"R@5 {metrics.get('recall@5', 0):.4f}；"
            f"MRR {metrics.get('mrr', 0):.4f}；"
            f"nDCG@5 {metrics.get('ndcg@5', 0):.4f} | "
            f"{'通过' if layer_passed('retrieval', checks) else '失败'} |"
        )
    answer = layers.get("answer")
    if answer is not None:
        lines.append(
            f"| 答案 | {answer['sample_count']} | {answer['completed']} | "
            f"baseline {answer['baseline_accuracy']:.1f}%；"
            f"full {answer['full_accuracy']:.1f}%；"
            f"失败 {answer['failure_count']} | "
            f"{'通过' if layer_passed('answer', checks) else '失败'} |"
        )

    if retrieval is not None:
        lines.extend(
            [
                "",
                "## 检索指标",
                "",
                f"- 向量提供方：`{retrieval['provider_identity']}`",
                f"- 语料：{retrieval['document_count']} 份文档 / "
                f"{retrieval['chunk_count']} 个片段",
                f"- 改写：{retrieval['rewrite_note']}",
                f"- 精排：{retrieval['rerank_note']}",
                "",
                "| 模式 | Recall@3 | Recall@5 | MRR | nDCG@5 | 每查询毫秒 |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for mode, metrics in retrieval["modes"].items():
            lines.append(
                f"| {mode} | {metrics['recall@3']:.4f} | "
                f"{metrics['recall@5']:.4f} | {metrics['mrr']:.4f} | "
                f"{metrics['ndcg@5']:.4f} | {metrics['per_query_ms']:.1f} |"
            )

    if answer is not None:
        lines.extend(
            [
                "",
                "## 答案正确率",
                "",
                "| 模式 | 正确数 | 正确率 |",
                "| --- | --- | --- |",
                f"| baseline | {answer['baseline_correct']}/{answer['completed']} | "
                f"{answer['baseline_accuracy']:.1f}% |",
                f"| full | {answer['full_correct']}/{answer['completed']} | "
                f"{answer['full_accuracy']:.1f}% |",
            ]
        )
        if answer["errors"]:
            lines.extend(["", "失败记录：", ""])
            lines.extend(f"- {item}" for item in answer["errors"])

    lines.extend(
        [
            "",
            "## 阈值检查",
            "",
            "| 层面 | 检查 | 实际 | 条件 | 结果 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for item in checks:
        actual = (
            f"{item['actual']:.4f}"
            if isinstance(item["actual"], float)
            else str(item["actual"])
        )
        threshold = (
            f"{item['threshold']:.4f}"
            if isinstance(item["threshold"], float)
            else str(item["threshold"])
        )
        lines.append(
            f"| {item['layer']} | {item['name']} | {actual} | "
            f"{item['comparison']} {threshold} | "
            f"{'通过' if item['passed'] else '失败'} |"
        )

    lines.extend(
        [
            "",
            "## 报告与局限",
            "",
            "- 详细 Agent 报告：`docs/agent-eval.md`；检索报告：`docs/rag-eval.md`；"
            "答案报告：`docs/rag-answer-eval.md`。",
            "- 本汇总 JSON：`docs/eval-summary.json`；固定 Markdown：`docs/eval-summary.md`。",
            "- mock 模式使用确定性 Agent 与固定业务夹具；hash-v1 只验证脚本和指标链路，"
            "不代表真实语义检索质量。",
            "- 真实模式依赖显式 `AI_LLM_*` 配置，答案评测包含回答与评判调用；"
            "请用 `--limit`、`--timeout` 控制条数、成本和超时。",
            "- LLM-as-Judge 与回答模型相同，存在自偏好与位置偏差，不能替代业务专家验收。",
            "",
        ]
    )
    return "\n".join(lines)


def render_json(summary: dict[str, Any]) -> str:
    """输出稳定缩进的中文 JSON，禁止 ASCII 转义便于审阅。"""
    return json.dumps(summary, ensure_ascii=False, indent=2) + "\n"


def write_reports(
    summary: dict[str, Any],
    markdown_path: Path = DEFAULT_REPORT_MD,
    json_path: Path = DEFAULT_REPORT_JSON,
) -> None:
    """把 Markdown 与 JSON 写到固定路径，目录不存在时自动创建。"""
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.write_text(render_markdown(summary), encoding="utf-8")
    json_path.write_text(render_json(summary), encoding="utf-8")


def build_summary(
    mode: str,
    layers: dict[str, dict[str, Any]],
    options: dict[str, Any],
    thresholds: dict[str, Any],
    started_at: float,
) -> dict[str, Any]:
    """装配最终报告对象，统一阈值检查与总状态。"""
    checks = build_checks(layers, thresholds)
    return {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "mode": mode,
        "duration_seconds": round(time.perf_counter() - started_at, 2),
        "options": options,
        "thresholds": thresholds,
        "layers": layers,
        "checks": checks,
        "passed": bool(checks) and all(item["passed"] for item in checks),
    }


async def execute(
    mode: str,
    settings: Settings,
    layers: list[str],
    limit: int,
    timeout_seconds: float,
    embedding_mode: str,
    retrieval_modes: list[str],
    metric_mode: str,
    refresh_rewrites: bool,
) -> dict[str, dict[str, Any]]:
    """按用户选择的层面顺序执行，避免未选中的外部依赖被意外调用。"""
    results: dict[str, dict[str, Any]] = {}
    if "agent" in layers:
        results["agent"] = await run_agent_layer(
            settings,
            limit,
            real=mode == "real",
        )
    if "retrieval" in layers:
        results["retrieval"] = await run_retrieval_layer(
            rag_eval.evaluation_settings(settings),
            retrieval_modes,
            metric_mode,
            limit,
            embedding_mode,
            refresh_rewrites,
        )
    if "answer" in layers:
        results["answer"] = await run_answer_layer(
            rag_eval.evaluation_settings(settings),
            limit,
            embedding_mode,
            timeout_seconds,
        )
    return results


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数；默认值同时支持环境变量，便于 CI/手工回归复用。"""
    parser = argparse.ArgumentParser(description="统一运行 Agent、检索与答案评测")
    parser.add_argument(
        "--mode",
        choices=("mock", "real"),
        default="real" if env_flag("AI_EVAL_REAL") else "mock",
        help="mock 不访问外网；real 复用 AI_LLM_* 真实模型配置",
    )
    parser.add_argument(
        "--layers",
        default=os.getenv("AI_EVAL_LAYERS", "agent"),
        help="逗号分隔：agent / retrieval / answer",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=int(os.getenv("AI_EVAL_LIMIT", "0") or 0),
        help="每层样本上限，0 表示全部；真实模式建议显式设置较小值",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=float(os.getenv("AI_EVAL_TIMEOUT", "45") or 45),
        help="答案与评判单次模型调用超时秒数",
    )
    parser.add_argument(
        "--embedding",
        choices=("auto", "hash"),
        default=None,
        help="默认 mock 使用 hash，real 使用 auto",
    )
    parser.add_argument(
        "--retrieval-modes",
        default=None,
        help="默认 mock 为 baseline，real 为 baseline,rewrite,full",
    )
    parser.add_argument(
        "--metric-mode",
        default="baseline",
        help="检索阈值比较使用的模式，默认 baseline",
    )
    parser.add_argument("--refresh-rewrites", action="store_true", help="忽略改写缓存")
    parser.add_argument("--min-agent-rate", type=float, default=None, help="Agent 最低成功率")
    parser.add_argument("--min-recall3", type=float, default=None, help="最低 Recall@3")
    parser.add_argument("--min-recall5", type=float, default=None, help="最低 Recall@5")
    parser.add_argument("--min-mrr", type=float, default=None, help="最低 MRR")
    parser.add_argument("--min-ndcg5", type=float, default=None, help="最低 nDCG@5")
    parser.add_argument(
        "--min-answer-baseline",
        type=float,
        default=None,
        help="baseline 最低正确率（百分比）",
    )
    parser.add_argument(
        "--min-answer-full",
        type=float,
        default=None,
        help="full 最低正确率（百分比）",
    )
    parser.add_argument(
        "--report-md",
        type=Path,
        default=DEFAULT_REPORT_MD,
        help="Markdown 汇总路径",
    )
    parser.add_argument(
        "--report-json",
        type=Path,
        default=DEFAULT_REPORT_JSON,
        help="JSON 汇总路径",
    )
    parser.add_argument("--no-write", action="store_true", help="只打印，不写报告文件")
    return parser


def resolve_options(args: argparse.Namespace) -> dict[str, Any]:
    """解析默认值并做成本、超时和模式联动校验。"""
    layers = parse_layers(args.layers)
    if args.mode == "mock" and "answer" in layers:
        raise ValueError("answer 层依赖真实模型，请使用 --mode real")
    if args.timeout < 5 or args.timeout > 180:
        raise ValueError("--timeout 必须在 5 到 180 秒之间")
    if args.limit < 0:
        raise ValueError("--limit 不能为负数")
    limit = args.limit
    if args.mode == "real" and limit == 0:
        limit = 3
        print("真实模式未设置 --limit，默认限制为每层 3 条以控制成本")
    embedding = args.embedding or ("hash" if args.mode == "mock" else "auto")
    retrieval_raw = args.retrieval_modes
    if retrieval_raw is None:
        retrieval_raw = (
            "baseline" if args.mode == "mock" else "baseline,rewrite,full"
        )
    retrieval_modes = parse_retrieval_modes(retrieval_raw)
    if args.metric_mode not in retrieval_modes:
        raise ValueError("--metric-mode 必须包含在 --retrieval-modes 中")
    return {
        "layers": layers,
        "limit": limit,
        "timeout_seconds": args.timeout,
        "embedding": embedding,
        "retrieval_modes": retrieval_modes,
        "metric_mode": args.metric_mode,
        "refresh_rewrites": args.refresh_rewrites,
        "report_md": str(args.report_md),
        "report_json": str(args.report_json),
    }


def main(argv: list[str] | None = None) -> int:
    """执行统一评测并输出固定路径报告；配置错误返回 2，阈值失败返回 1。"""
    sys.stdout.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        options = resolve_options(args)
    except ValueError as error:
        print(f"参数错误：{error}")
        return 2

    settings = get_settings().model_copy(update={"agent_backend": "python"})
    if args.mode == "real" and not settings.llm_configured:
        print(
            "真实模型模式缺少 AI_LLM_API_KEY / AI_LLM_BASE_URL / AI_LLM_MODEL，"
            "已中止，未静默改用 mock。"
        )
        return 2

    thresholds = {
        "agent_success_rate": (
            args.min_agent_rate
            if args.min_agent_rate is not None
            else (100.0 if args.mode == "mock" else None)
        ),
        "retrieval": {
            "recall@3": args.min_recall3,
            "recall@5": args.min_recall5,
            "mrr": args.min_mrr,
            "ndcg@5": args.min_ndcg5,
        },
        "answer_baseline_rate": args.min_answer_baseline,
        "answer_full_rate": args.min_answer_full,
    }
    started = time.perf_counter()
    print(
        f"评测开始：mode={args.mode}, layers={','.join(options['layers'])}, "
        f"limit={options['limit']}, timeout={options['timeout_seconds']}s"
    )
    try:
        layers = asyncio.run(
            execute(
                args.mode,
                settings,
                options["layers"],
                options["limit"],
                options["timeout_seconds"],
                options["embedding"],
                options["retrieval_modes"],
                options["metric_mode"],
                options["refresh_rewrites"],
            )
        )
    except Exception as error:  # noqa: BLE001
        print(f"评测执行失败：{type(error).__name__}: {error}")
        return 2

    options["retrieval_metric_mode"] = options.pop("metric_mode")
    options.pop("report_md")
    options.pop("report_json")
    summary = build_summary(args.mode, layers, options, thresholds, started)
    print(render_markdown(summary))
    if not args.no_write:
        write_reports(summary, args.report_md, args.report_json)
        print(f"Markdown 报告：{args.report_md}")
        print(f"JSON 报告：{args.report_json}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
