"""统一评测汇总、阈值判定与报告输出。"""

import importlib.util
import json
import time
from pathlib import Path

AI_ROOT = Path(__file__).resolve().parents[1]


def _load_suite():
    """按文件路径加载统一评测脚本，避免 scripts 必须成为 Python 包。"""
    path = AI_ROOT / "scripts" / "eval_suite.py"
    spec = importlib.util.spec_from_file_location("eval_suite_script", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _layers(passed: int = 20, metric: float = 0.5, failures: int = 0):
    """构造覆盖三类层面的最小结果，供阈值与报告测试复用。"""
    return {
        "agent": {
            "case_count": 20,
            "passed": passed,
            "success_rate": passed / 20 * 100,
            "execution_error_count": 0,
            "execution_errors": [],
            "failures": [] if passed == 20 else [{"id": "case-1"}],
        },
        "retrieval": {
            "document_count": 42,
            "chunk_count": 49,
            "query_count": 80,
            "provider_identity": "hash-v1:1024",
            "rewrite_note": "本次未启用",
            "rerank_note": "本次未启用",
            "metric_mode": "baseline",
            "modes": {
                "baseline": {
                    "recall@3": metric,
                    "recall@5": metric,
                    "mrr": metric,
                    "ndcg@5": metric,
                    "per_query_ms": 7.0,
                    "categories": {},
                }
            },
        },
        "answer": {
            "sample_count": 5,
            "completed": 5 - failures,
            "failure_count": failures,
            "baseline_correct": 4,
            "full_correct": 5,
            "baseline_accuracy": 80.0,
            "full_accuracy": 100.0,
            "provider_identity": "hash-v1:1024",
            "errors": ["judge timeout"] if failures else [],
        },
    }


def _options(metric_mode: str = "baseline"):
    """返回不含密钥的运行参数快照。"""
    return {
        "layers": ["agent", "retrieval", "answer"],
        "limit": 5,
        "timeout_seconds": 45,
        "embedding": "hash",
        "retrieval_modes": ["baseline"],
        "retrieval_metric_mode": metric_mode,
    }


def test_threshold_checks_pass_and_fail_explicitly(monkeypatch):
    """达标时总状态通过，指标下降或评判缺失时明确判失败。"""
    suite = _load_suite()
    monkeypatch.setattr(suite, "git_commit", lambda: "test-sha")
    thresholds = {
        "agent_success_rate": 100.0,
        "retrieval": {"recall@3": 0.4, "recall@5": 0.4, "mrr": 0.4, "ndcg@5": 0.4},
        "answer_baseline_rate": 70.0,
        "answer_full_rate": 90.0,
    }
    passed = suite.build_summary(
        "mock",
        _layers(),
        _options(),
        thresholds,
        time.perf_counter(),
    )
    assert passed["passed"] is True

    failed = suite.build_summary(
        "mock",
        _layers(passed=19, metric=0.3, failures=1),
        _options(),
        thresholds,
        time.perf_counter(),
    )
    assert failed["passed"] is False
    failed_checks = {item["name"] for item in failed["checks"] if not item["passed"]}
    assert "成功率" in failed_checks
    assert "recall@3 阈值" in failed_checks
    assert "完成评判" in failed_checks
    assert "调用失败" in failed_checks


def test_reports_are_utf8_and_include_fixed_paths(tmp_path, monkeypatch):
    """Markdown 与 JSON 都写真实路径，JSON 可解析且不包含密钥字段。"""
    suite = _load_suite()
    monkeypatch.setattr(suite, "git_commit", lambda: "test-sha")
    summary = suite.build_summary(
        "mock",
        _layers(),
        _options(),
        {"agent_success_rate": 100.0, "retrieval": {}, "answer_baseline_rate": None},
        time.perf_counter(),
    )
    markdown_path = tmp_path / "docs" / "eval-summary.md"
    json_path = tmp_path / "docs" / "eval-summary.json"
    suite.write_reports(summary, markdown_path, json_path)

    markdown = markdown_path.read_text(encoding="utf-8")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert "# 评测汇总" in markdown
    assert "| Agent | 20 | 20 |" in markdown
    assert "| 检索 | 80 | baseline |" in markdown
    assert payload["schema_version"] == 1
    assert payload["layers"]["retrieval"]["provider_identity"] == "hash-v1:1024"
    assert "api_key" not in json_path.read_text(encoding="utf-8").lower()


def test_mock_mode_rejects_answer_layer():
    """答案层必须显式使用真实模型，不能以 mock 结果冒充回归。"""
    suite = _load_suite()
    args = suite.build_parser().parse_args(
        ["--mode", "mock", "--layers", "answer"]
    )
    try:
        suite.resolve_options(args)
    except ValueError as error:
        assert "真实模型" in str(error)
    else:
        raise AssertionError("mock 模式应拒绝 answer 层")
