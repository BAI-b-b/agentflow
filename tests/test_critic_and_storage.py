"""Critic 复核、历史持久化、规则规划器的针对性测试。"""

import tempfile

import pytest

from backend.agents.critic import CriticAgent
from backend.engine.workflow import WorkflowEngine
from backend.models import TaskNode, TaskStatus, Workflow
from backend.planner.rule_planner import RulePlanner
from backend.storage import HistoryStore
from backend.tools.base import ToolRegistry
from backend.tools.builtin import register_builtin_tools


@pytest.fixture()
def registry():
    return register_builtin_tools(ToolRegistry())


def test_critic_pass():
    engine = WorkflowEngine(register_builtin_tools(ToolRegistry()))
    import asyncio

    workflow = Workflow(
        id="wf_c1",
        nodes=[TaskNode(id="t", tool="calculator", params={"expression": "1+1"})],
    )
    result = asyncio.run(engine.execute(workflow))
    verdict = CriticAgent().review(result)
    assert verdict.passed is True
    assert verdict.reasons == []


def test_critic_fails_on_failure():
    engine = WorkflowEngine(register_builtin_tools(ToolRegistry()))
    import asyncio

    workflow = Workflow(
        id="wf_c2",
        nodes=[
            TaskNode(id="bad", tool="not_exist", params={}),
            TaskNode(
                id="down",
                tool="calculator",
                params={"expression": "1+1"},
                depends_on=["bad"],
            ),
        ],
    )
    result = asyncio.run(engine.execute(workflow))
    verdict = CriticAgent().review(result)
    assert verdict.passed is False
    assert any("bad" in r for r in verdict.reasons)
    assert verdict.needs_human is True


def test_history_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        store = HistoryStore(f"{tmp}/test.db")
        engine = WorkflowEngine(register_builtin_tools(ToolRegistry()))
        import asyncio

        workflow = Workflow(
            id="wf_h1",
            name="测试",
            nodes=[TaskNode(id="t", tool="calculator", params={"expression": "2+2"})],
        )
        result = asyncio.run(engine.execute(workflow))
        exec_id = store.save(workflow, result, instruction="算 2+2", verdict={"passed": True})
        listed = store.list()
        assert len(listed) == 1
        detail = store.get(exec_id)
        assert detail["instruction"] == "算 2+2"
        assert detail["result_json"]["status"] == "succeeded"
        assert store.stats()["succeeded"] == 1


def test_rule_planner_distinct_intents():
    planner = RulePlanner(register_builtin_tools(ToolRegistry()))
    calc = planner.plan("算一下 3*7")
    stats = planner.plan("统计 hello world 的字数")
    search = planner.plan("搜索 LangChain 并总结")
    assert [n.tool for n in calc.nodes] == ["calculator"]
    assert [n.tool for n in stats.nodes] == ["text_stats"]
    assert [n.tool for n in search.nodes] == ["mock_search", "mock_llm"]
    assert search.nodes[1].depends_on == ["t_search"]


def test_rule_planner_chinese_numbers():
    planner = RulePlanner(register_builtin_tools(ToolRegistry()))
    cases = {
        "三点五乘以二": "3.5*2",
        "帮我算一下三点五乘以二": "3.5*2",
        "十除以二": "10/2",
        "计算二加三": "2+3",
        "二十三减七": "23-7",
        "计算 (1+2)*3": "(1+2)*3",
    }
    for text, expected in cases.items():
        nodes = planner.plan(text).nodes
        assert nodes[0].tool == "calculator", text
        assert nodes[0].params["expression"] == expected, text


def test_critic_report_quality():
    """报告过短/无结构时应被 Critic 拦下，正常报告通过。"""
    from backend.models import TaskResult

    engine = WorkflowEngine(register_builtin_tools(ToolRegistry()))
    import asyncio

    workflow = Workflow(
        id="wf_quality",
        nodes=[TaskNode(id="t", tool="calculator", params={"expression": "1+1"})],
    )
    result = asyncio.run(engine.execute(workflow))
    # 注入一个带报告的伪结果：短报告应 FAIL
    result.task_results.append(
        TaskResult(task_id="report", status=TaskStatus.SUCCEEDED, output={"markdown": "短"})
    )
    verdict = CriticAgent(min_report_chars=80).review(result)
    assert verdict.passed is False
    assert any("报告质量" in r for r in verdict.reasons)

    # 正常长度且带标题的报告应通过
    result.task_results[-1].output = {"markdown": "# 体检报告\n\n" + "内容" * 60}
    verdict2 = CriticAgent(min_report_chars=80).review(result)
    assert verdict2.passed is True
