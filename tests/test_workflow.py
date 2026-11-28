"""工作流引擎单元测试：依赖解析、并行、失败传播、占位符注入。"""

import asyncio

import pytest

from backend.engine.workflow import WorkflowEngine
from backend.models import TaskNode, TaskStatus, Workflow
from backend.tools.base import ToolRegistry
from backend.tools.builtin import register_builtin_tools


@pytest.fixture()
def engine() -> WorkflowEngine:
    registry = register_builtin_tools(ToolRegistry())
    return WorkflowEngine(registry, max_concurrency=3)


@pytest.mark.asyncio
async def test_linear_dag(engine):
    workflow = Workflow(
        id="wf_test_1",
        nodes=[
            TaskNode(id="t1", tool="calculator", params={"expression": "2+3"}),
            TaskNode(
                id="t2",
                tool="text_stats",
                params={"text": "result={{t1.output.value}}"},
                depends_on=["t1"],
            ),
        ],
    )
    result = await engine.execute(workflow)
    assert result.status == TaskStatus.SUCCEEDED
    assert result.task_results[0].output["value"] == 5
    # 占位符应被替换为 5，text_stats 统计 "result=5" -> 8 chars
    assert result.task_results[1].output["chars"] == 8


@pytest.mark.asyncio
async def test_parallel_levels(engine):
    workflow = Workflow(
        id="wf_test_2",
        nodes=[
            TaskNode(id="a", tool="calculator", params={"expression": "1+1"}),
            TaskNode(id="b", tool="calculator", params={"expression": "2+2"}),
            TaskNode(id="c", tool="calculator", params={"expression": "3+3"}),
        ],
    )
    result = await engine.execute(workflow)
    assert result.status == TaskStatus.SUCCEEDED
    assert len(result.task_results) == 3


@pytest.mark.asyncio
async def test_cycle_detection(engine):
    workflow = Workflow(
        id="wf_test_3",
        nodes=[
            TaskNode(id="a", tool="calculator", params={"expression": "1+1"}, depends_on=["b"]),
            TaskNode(id="b", tool="calculator", params={"expression": "2+2"}, depends_on=["a"]),
        ],
    )
    with pytest.raises(ValueError, match="环"):
        await engine.execute(workflow)


@pytest.mark.asyncio
async def test_failure_propagates_skip(engine):
    workflow = Workflow(
        id="wf_test_4",
        nodes=[
            TaskNode(id="bad", tool="not_exist_tool", params={}),
            TaskNode(
                id="downstream",
                tool="calculator",
                params={"expression": "1+1"},
                depends_on=["bad"],
            ),
        ],
    )
    result = await engine.execute(workflow)
    assert result.status == TaskStatus.FAILED
    statuses = {r.task_id: r.status for r in result.task_results}
    assert statuses["bad"] == TaskStatus.FAILED
    assert statuses["downstream"] == TaskStatus.SKIPPED


@pytest.mark.asyncio
async def test_retry_on_failure(engine):
    """工具首次失败，重试后成功（通过可变闭包模拟）。"""
    calls = {"n": 0}

    def flaky() -> dict:
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("transient")
        return {"ok": True}

    from backend.tools.base import BaseTool, ToolParameter

    tool = BaseTool(
        name="flaky_tool",
        description="test",
        parameters=[],
        callable=flaky,
    )
    engine.registry.register(tool)
    workflow = Workflow(
        id="wf_test_5",
        nodes=[TaskNode(id="t", tool="flaky_tool", params={}, max_retries=2)],
    )
    result = await engine.execute(workflow)
    assert result.status == TaskStatus.SUCCEEDED
    assert calls["n"] == 2
