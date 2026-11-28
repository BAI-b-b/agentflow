"""最小使用示例：不启动 HTTP 服务，直接在代码中使用引擎。

运行：
    python examples/basic_usage.py
"""

import asyncio
import sys
from pathlib import Path

# 允许从任意目录直接运行本脚本：把项目根目录加入 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.engine.workflow import WorkflowEngine  # noqa: E402
from backend.models import TaskNode, TaskStatus, Workflow
from backend.planner.rule_planner import RulePlanner
from backend.tools.base import ToolRegistry
from backend.tools.builtin import register_builtin_tools


async def main() -> None:
    # 1. 装配依赖
    registry = register_builtin_tools(ToolRegistry())
    engine = WorkflowEngine(registry, max_concurrency=3)
    planner = RulePlanner(registry)

    # 2. 自然语言 -> 工作流
    instruction = "搜索 DAG 工作流引擎并总结一下"
    workflow = planner.plan(instruction)
    print(f"规划出 {len(workflow.nodes)} 个任务：")
    for node in workflow.nodes:
        print(f"  - {node.id}: {node.tool} (依赖: {node.depends_on})")

    # 3. 执行工作流
    result = await engine.execute(workflow)
    print(f"\n执行状态: {result.status.value} · 耗时 {result.elapsed_ms:.1f} ms")
    for task in result.task_results:
        print(f"  [{task.status.value}] {task.task_id}: {task.output or task.error}")

    # 4. 自定义 DAG：并行计算 + 依赖注入
    custom = Workflow(
        id="wf_custom",
        name="并行计算示例",
        nodes=[
            TaskNode(id="a", tool="calculator", params={"expression": "10+5"}),
            TaskNode(id="b", tool="calculator", params={"expression": "6*7"}),
            TaskNode(
                id="sum",
                tool="calculator",
                params={"expression": "{{a.output.value}}+{{b.output.value}}"},
                depends_on=["a", "b"],
            ),
        ],
    )
    result2 = await engine.execute(custom)
    assert result2.status == TaskStatus.SUCCEEDED
    final = next(r for r in result2.task_results if r.task_id == "sum")
    print(f"\n自定义 DAG 最终结果 (15+42): {final.output['value']}")


if __name__ == "__main__":
    asyncio.run(main())
