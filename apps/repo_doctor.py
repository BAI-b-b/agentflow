"""RepoDoctor · 仓库体检 Agent。

这是一个具体应用，不是演示：输入一个本地代码仓库，自动完成
    1. 文件盘点（真实遍历）
    2. AST 静态扫描（真实解析）
    3. 运行测试（真实子进程）
    4. 生成 Markdown 体检报告（真实落盘）

其中 1/2/3 无依赖，并行执行；4 依赖三者，体现了 DAG 的依赖注入。

CLI:
    python apps/repo_doctor.py <仓库路径> [--report report.md]

API:
    POST /api/v1/apps/repo-doctor  {"path": "...", "run_tests": true}
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.agents.critic import CriticAgent, ReviewVerdict  # noqa: E402
from backend.engine.workflow import WorkflowEngine  # noqa: E402
from backend.models import TaskNode, TaskStatus, Workflow  # noqa: E402
from backend.storage import HistoryStore  # noqa: E402
from backend.tools.base import ToolRegistry  # noqa: E402
from backend.tools.builtin import register_builtin_tools  # noqa: E402
from backend.tools.realworld import register_realworld_tools  # noqa: E402


def build_workflow(repo_path: str, run_tests: bool = True) -> Workflow:
    """构造体检 DAG。"""
    nodes: List[TaskNode] = [
        TaskNode(
            id="inventory",
            tool="file_inventory",
            params={"path": repo_path, "large_bytes": 100000},
        ),
        TaskNode(
            id="static",
            tool="ast_scan",
            params={"path": repo_path, "max_lines": 60},
        ),
    ]
    if run_tests:
        nodes.append(
            TaskNode(
                id="tests",
                tool="run_pytest",
                params={"path": str(Path(repo_path) / "tests")},
                timeout_seconds=180,
                max_retries=0,
            )
        )

    depends = ["inventory", "static"] + (["tests"] if run_tests else [])
    nodes.append(
        TaskNode(
            id="report",
            tool="report_builder",
            params={
                "inventory": "{{inventory.output}}",
                "static": "{{static.output}}",
                "tests": "{{tests.output}}" if run_tests else "",
            },
            depends_on=depends,
        )
    )
    return Workflow(
        id=f"repo_doctor_{int(time.time())}",
        name="仓库体检",
        description=f"体检目标: {repo_path}",
        nodes=nodes,
    )


def run_doctor(
    repo_path: str,
    run_tests: bool = True,
    store: HistoryStore | None = None,
) -> Dict[str, Any]:
    """执行体检，返回结构化结果。"""
    registry = ToolRegistry()
    register_builtin_tools(registry)
    register_realworld_tools(registry)

    # 报告生成器是应用层工具，动态注册
    from backend.tools.base import BaseTool, ToolParameter

    registry.register(
        BaseTool(
            name="report_builder",
            description="汇总体检数据生成 Markdown 报告",
            parameters=[
                ToolParameter(name="inventory", type="string"),
                ToolParameter(name="static", type="string"),
                ToolParameter(name="tests", type="string"),
            ],
            callable=_build_report,
        )
    )

    engine = WorkflowEngine(registry, max_concurrency=4)
    workflow = build_workflow(repo_path, run_tests)

    import asyncio

    result = asyncio.run(engine.execute(workflow))

    # 多 Agent 协作：Critic 复核
    critic = CriticAgent()
    verdict: ReviewVerdict = critic.review(result)

    if store is not None:
        store.save(
            workflow,
            result,
            instruction=f"体检 {repo_path}",
            verdict=verdict.to_dict(),
        )

    outputs = {r.task_id: r.output for r in result.task_results}
    return {
        "workflow_id": workflow.id,
        "status": result.status.value,
        "elapsed_ms": result.elapsed_ms,
        "inventory": outputs.get("inventory"),
        "static": outputs.get("static"),
        "tests": outputs.get("tests"),
        "report": outputs.get("report"),
        "verdict": verdict.to_dict(),
        "task_results": [r.model_dump(mode="json") for r in result.task_results],
    }


def _build_report(inventory: Any, static: Any, tests: Any) -> Dict[str, Any]:
    """把各工具输出拼成 Markdown 报告（真实字符串处理）。"""
    def as_obj(value: Any) -> Dict[str, Any]:
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            import ast as _ast

            try:
                parsed = _ast.literal_eval(value)
                return parsed if isinstance(parsed, dict) else {}
            except Exception:  # noqa: BLE001
                return {}
        return {}

    inv = as_obj(inventory)
    sta = as_obj(static)
    tst = as_obj(tests)

    lines = [
        "# 仓库体检报告",
        "",
        f"- 扫描路径: `{inv.get('path', 'N/A')}`",
        f"- 文件总数: {inv.get('total_files', 0)}",
        f"- 静态问题: {sta.get('issue_count', 0)}",
        f"- 测试状态: {'通过' if tst.get('passed') else '未通过/未运行'}",
        "",
        "## 文件类型分布",
        "",
    ]
    for ext, count in list(inv.get("by_extension", {}).items())[:10]:
        lines.append(f"- `{ext}`: {count}")
    lines.extend(["", "## 静态问题（前 20 条）", ""])
    for issue in sta.get("issues", [])[:20]:
        lines.append(
            f"- `{issue.get('rule')}` {issue.get('file')}:{issue.get('line')} — {issue.get('message')}"
        )
    if tst:
        lines.extend(["", "## 测试结果", "", f"- 摘要: {tst.get('summary', 'N/A')}"])

    markdown = "\n".join(lines)
    return {"markdown": markdown, "chars": len(markdown)}


def main() -> int:
    parser = argparse.ArgumentParser(description="RepoDoctor 仓库体检 Agent")
    parser.add_argument("path", help="要体检的仓库路径")
    parser.add_argument("--report", default="", help="报告输出文件（Markdown）")
    parser.add_argument("--no-tests", action="store_true", help="跳过 pytest")
    args = parser.parse_args()

    result = run_doctor(args.path, run_tests=not args.no_tests)
    print(f"状态: {result['status']} · 耗时 {result['elapsed_ms']:.1f} ms")
    print(f"文件数: {result['inventory']['total_files']} · 静态问题: {result['static']['issue_count']}")
    print(f"Critic: {'PASS' if result['verdict']['passed'] else 'FAIL'} {result['verdict']['reasons']}")

    markdown = result["report"]["markdown"] if result.get("report") else ""
    if args.report:
        Path(args.report).write_text(markdown, encoding="utf-8")
        print(f"报告已写入: {args.report}")
    else:
        print("\n" + markdown)
    return 0 if result["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
