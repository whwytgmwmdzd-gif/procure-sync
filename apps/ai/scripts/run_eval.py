"""运行 Agent 工具调用评估集，输出成功率并写入 docs/agent-eval.md。"""

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import SecretStr

# 直接从源码目录导入，评估脚本无需安装服务包。
AI_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = AI_ROOT.parents[1]
sys.path.insert(0, str(AI_ROOT))

from app.config import Settings  # noqa: E402
from app.prompts import SYSTEM_PROMPT_SPEC, TOOL_PROMPT_SPEC  # noqa: E402
from app.schemas.api import ChatMessage  # noqa: E402
from app.services.agent import stream_agent  # noqa: E402
from app.services.business_api import BusinessError  # noqa: E402
from app.services.confirmations import ConfirmationStore  # noqa: E402

# 固定物料夹具：油和电缆低于安全库存，轴承库存充足。
MATERIALS = [
    {
        "id": "11111111-1111-1111-1111-111111111111",
        "code": "MAT-001",
        "name": "抗磨液压油",
        "spec": "46#",
        "unit": "桶",
        "status": "enabled",
        "balance": 4,
        "safetyStock": 10,
    },
    {
        "id": "22222222-2222-2222-2222-222222222222",
        "code": "MAT-002",
        "name": "深沟球轴承",
        "spec": "6204",
        "unit": "套",
        "status": "enabled",
        "balance": 30,
        "safetyStock": 20,
    },
    {
        "id": "33333333-3333-3333-3333-333333333333",
        "code": "MAT-003",
        "name": "矿用电缆",
        "spec": "MY-0.38/0.66",
        "unit": "米",
        "status": "enabled",
        "balance": 60,
        "safetyStock": 100,
    },
]

SUPPLIERS = [
    {
        "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "code": "SUP-001",
        "name": "华北机电设备有限公司",
        "contactName": "张经理",
        "contactPhone": "13800000001",
        "email": "sales@example.test",
        "status": "enabled",
    },
    {
        "id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        "code": "SUP-002",
        "name": "中原物资供应中心",
        "contactName": "李经理",
        "contactPhone": "13800000002",
        "email": "buy@example.test",
        "status": "disabled",
    },
]

REQUESTS = {
    "PR-20261204103000-123": {
        "id": "request-1",
        "requestNo": "PR-20261204103000-123",
        "title": "车间液压油补充",
        "status": "approved",
        "totalAmount": "120.00",
        "applicant": {"displayName": "王采购"},
        "createdAt": "2026-12-04T10:30:00+08:00",
        "submittedAt": "2026-12-04T10:35:00+08:00",
        "items": [
            {
                "quantity": "12",
                "unitPrice": "10",
                "amount": "120",
                "material": {"name": "抗磨液压油", "code": "MAT-001", "unit": "桶"},
            }
        ],
        "approvals": [
            {
                "action": "approve",
                "comment": "同意采购",
                "approver": {"displayName": "李审批"},
                "createdAt": "2026-12-04T11:00:00+08:00",
            }
        ],
    }
}


def inventory_items(keyword: str | None) -> list[dict[str, Any]]:
    """把夹具物料转换成库存接口返回结构，并按关键字过滤。"""
    items = []
    for material in MATERIALS:
        if keyword and keyword not in material["name"] and keyword not in material["code"]:
            continue
        safety = material["safetyStock"]
        balance = material["balance"]
        items.append(
            {
                "materialId": material["id"],
                "code": material["code"],
                "name": material["name"],
                "spec": material["spec"],
                "unit": material["unit"],
                "status": material["status"],
                "balance": balance,
                "safetyStock": safety,
                "belowSafety": balance < safety,
                "shortage": max(safety - balance, 0),
            }
        )
    return items


class FixtureBusiness:
    """评估专用业务实现，返回固定数据并可对指定路径注入延迟。"""

    def __init__(self, delay: dict[str, Any] | None = None):
        """保存延迟配置，不连接真实业务服务。"""
        self.delay = delay or {}
        self.posted: list[dict[str, Any]] = []

    async def _maybe_delay(self, path: str) -> None:
        """模拟慢接口，让工具运行时超时分支可被稳定复现。"""
        if self.delay and path.startswith(str(self.delay.get("path", ""))):
            await asyncio.sleep(float(self.delay.get("ms", 0)) / 1000)

    async def get(self, path: str, authorization: str, params: dict | None = None):
        """按路径返回库存、供应商、物料或申请单夹具。"""
        await self._maybe_delay(path)
        if path == "/inventory/summary":
            keyword = (params or {}).get("keyword")
            items = inventory_items(keyword)
            return {"items": items, "total": len(items)}
        if path == "/suppliers":
            keyword = (params or {}).get("keyword")
            items = [
                supplier
                for supplier in SUPPLIERS
                if not keyword or keyword in supplier["name"] or keyword in supplier["code"]
            ]
            return {"items": items, "total": len(items)}
        if path.startswith("/suppliers/"):
            supplier_id = path.rsplit("/", 1)[-1]
            supplier = next((item for item in SUPPLIERS if item["id"] == supplier_id), None)
            if not supplier:
                raise BusinessError("not_found", "供应商不存在", 404)
            return supplier
        if path.startswith("/materials/"):
            material_id = path.rsplit("/", 1)[-1]
            material = next((item for item in MATERIALS if item["id"] == material_id), None)
            if not material:
                raise BusinessError("not_found", "物料不存在", 404)
            return material
        if path.startswith("/purchase-requests/by-no/"):
            request_no = path.rsplit("/", 1)[-1]
            request = REQUESTS.get(request_no)
            if not request:
                raise BusinessError("not_found", "采购申请不存在", 404)
            return request
        raise BusinessError("not_found", "没有找到对应的业务数据。", 404)

    async def post(self, path: str, authorization: str, payload: dict):
        """记录确认写入，返回固定申请单。"""
        self.posted.append(payload)
        return {"id": "request-2", "requestNo": "PR-20261204110000-456", "status": "draft"}


async def run_case(
    case: dict[str, Any],
    base_settings: Settings | None = None,
) -> dict[str, Any]:
    """执行一个评估用例；传入真实模型配置时复用同一夹具跑真实回归。"""
    delay = case.get("delay")
    business = FixtureBusiness(delay)
    if base_settings is None:
        settings = Settings(
            llm_api_key=SecretStr(""),
            tool_timeout_seconds=float(case.get("tool_timeout_ms", 8000)) / 1000,
            agent_timeout_seconds=10,
        )
    else:
        settings = base_settings.model_copy(
            update={
                "tool_timeout_seconds": float(case.get("tool_timeout_ms", 8000)) / 1000,
                "agent_timeout_seconds": 30,
            }
        )
    tools: list[str] = []
    results: list[dict[str, Any]] = []
    tokens: list[str] = []
    execution_errors: list[str] = []
    confirmation = None
    async for name, payload in stream_agent(
        settings,
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        ConfirmationStore(300),
        [ChatMessage(role="user", content=case["input"])],
        [],
        "Bearer eval",
        business,
        user={"id": "eval-user", "role": "admin"},
    ):
        if name == "tool_call":
            tools.append(payload["name"])
        elif name == "tool_result":
            results.append(payload)
            if payload.get("confirmation"):
                confirmation = payload["confirmation"]
        elif name == "token":
            tokens.append(payload.get("content", ""))
        elif name == "error":
            message = payload.get("message") if isinstance(payload, dict) else str(payload)
            execution_errors.append(str(message))

    expect = case.get("expect", {})
    final_text = "".join(tokens)
    last_error = (results[-1].get("error") or {}).get("code") if results else None
    if "tool_error" in expect:
        tool_status_ok = last_error == expect["tool_error"]
    elif "tool_ok" in expect:
        tool_status_ok = bool(results) and results[-1].get("ok") is True
    else:
        tool_status_ok = True
    checks = {
        "工具序列": tools == case.get("expected_tools", []),
        "结果状态": tool_status_ok,
        "确认标记": (
            bool(confirmation) == bool(expect["confirmation"])
            if "confirmation" in expect
            else True
        ),
        "最终文本": expect.get("final_contains", "") in final_text,
    }
    passed = all(checks.values())
    failed = [name for name, ok in checks.items() if not ok]
    return {
        "id": case["id"],
        "input": case["input"],
        "expected_tools": case.get("expected_tools", []),
        "actual_tools": tools,
        "passed": passed,
        "failed_checks": failed,
        "execution_errors": execution_errors,
        "final_text": final_text[:300],
    }


def render_report(results: list[dict[str, Any]], success_rate: float) -> str:
    """生成可提交的评估报告，包含失败用例明细。"""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    lines = [
        "# Agent 工具调用评估",
        "",
        f"- 运行时间：{now}",
        (
            "- 运行模式：未配置 `AI_LLM_API_KEY` 的确定性 mock Agent；"
            "业务数据使用固定夹具，不依赖真实数据库。"
        ),
        f"- 提示词版本：{SYSTEM_PROMPT_SPEC.label}、{TOOL_PROMPT_SPEC.label}",
        f"- 用例总数：{len(results)}，通过：{sum(1 for item in results if item['passed'])}，"
        f"成功率：{success_rate:.1f}%",
        "",
        "| 编号 | 输入 | 期望工具序列 | 实际工具序列 | 结果 | 失败检查 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        expected = " → ".join(item["expected_tools"]) or "无工具"
        actual = " → ".join(item["actual_tools"]) or "无工具"
        status = "通过" if item["passed"] else "失败"
        failed = "、".join(item["failed_checks"]) or "-"
        lines.append(
            f"| {item['id']} | {item['input']} | {expected} | {actual} | {status} | {failed} |"
        )
    failures = [item for item in results if not item["passed"]]
    if failures:
        lines.extend(["", "## 失败用例", ""])
        for item in failures:
            lines.append(
                f"- `{item['id']}`：失败检查 {item['failed_checks']}；"
                f"最终输出：{item['final_text']}"
            )
    else:
        lines.extend(["", "全部用例通过。"])
    lines.append("")
    return "\n".join(lines)


async def run_all(
    cases: list[dict[str, Any]],
    base_settings: Settings | None = None,
) -> list[dict[str, Any]]:
    """顺序执行全部用例，保持报告顺序与评估集一致。"""
    results = []
    for case in cases:
        results.append(await run_case(case, base_settings))
    return results


def main() -> int:
    """加载 YAML、执行评估、打印摘要并按需写入报告。"""
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="运行 Agent 工具调用评估")
    parser.add_argument("--no-write", action="store_true", help="只打印结果，不更新文档")
    args = parser.parse_args()
    case_file = AI_ROOT / "tests" / "eval" / "cases.yaml"
    cases = yaml.safe_load(case_file.read_text(encoding="utf-8"))["cases"]
    results = asyncio.run(run_all(cases))
    passed = sum(1 for item in results if item["passed"])
    success_rate = passed / len(results) * 100 if results else 0.0
    print(f"评估完成：{passed}/{len(results)} 通过，成功率 {success_rate:.1f}%")
    for item in results:
        if not item["passed"]:
            print(f"失败 {item['id']}：{item['failed_checks']} -> {item['final_text'][:80]}")
    if not args.no_write:
        report = render_report(results, success_rate)
        target = REPO_ROOT / "docs" / "agent-eval.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(report, encoding="utf-8")
        print(f"报告已写入 {target}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
