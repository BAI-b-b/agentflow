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


def test_critic_llm_merge_and_degrade():
    """LLM 通过/否决/异常降级：异常一律回落到规则结论。"""
    import asyncio

    from backend.agents.critic import CriticAgent, ReviewVerdict
    from backend.models import TaskResult, WorkflowResult

    result = WorkflowResult(
        workflow_id="wf_llm",
        status=TaskStatus.SUCCEEDED,
        task_results=[
            TaskResult(
                task_id="t", status=TaskStatus.SUCCEEDED,
                output={"value": 42}, elapsed_ms=1.0,
            )
        ],
        elapsed_ms=1.0,
    )

    async def approve(_):
        return ReviewVerdict(passed=True)

    async def reject(_):
        return ReviewVerdict(passed=False, reasons=["报告太空洞"])

    async def broken(_):
        raise RuntimeError("LLM 不可用")

    ok = asyncio.run(CriticAgent(llm_reviewer=approve).areview(result))
    assert ok.passed is True

    no = asyncio.run(CriticAgent(llm_reviewer=reject).areview(result))
    assert no.passed is False
    assert any("LLM: 报告太空洞" in r for r in no.reasons)

    degraded = asyncio.run(CriticAgent(llm_reviewer=broken).areview(result))
    assert degraded.passed is True  # 异常降级，规则层判定通过


def test_critic_rule_failure_not_overridden_by_llm():
    """规则层的失败是硬约束，LLM 不能把它翻成通过。"""
    import asyncio

    from backend.agents.critic import CriticAgent, ReviewVerdict
    from backend.models import TaskResult, WorkflowResult

    result = WorkflowResult(
        workflow_id="wf_hard",
        status=TaskStatus.FAILED,
        task_results=[TaskResult(task_id="bad", status=TaskStatus.FAILED, error="boom")],
    )

    async def approve(_):
        return ReviewVerdict(passed=True)

    verdict = asyncio.run(CriticAgent(llm_reviewer=approve).areview(result))
    assert verdict.passed is False
    assert any("失败节点" in r for r in verdict.reasons)


def test_critic_parse_llm_json():
    """LLM 输出常带代码块包裹或前后废话，解析器要能兜住。"""
    from backend.agents.critic import _parse_json

    assert _parse_json('```json\n{"passed": true, "reasons": []}\n```') == {
        "passed": True, "reasons": [],
    }
    assert _parse_json('结论：{"passed": false, "reasons": ["x"]} 以上') == {
        "passed": False, "reasons": ["x"],
    }
    assert _parse_json("not json") is None


def test_rule_planner_date_countdown():
    """日期倒计时意图应交给 date_diff，不再落入 mock_llm 兜底。"""
    planner = RulePlanner(register_builtin_tools(ToolRegistry()))
    nodes = planner.plan("距离2027年还有多久").nodes
    assert len(nodes) == 1
    assert nodes[0].tool == "date_diff"
    assert nodes[0].params["target"] == "2027年"


def test_rule_planner_fact_question():
    """事实问答应规划为 检索 → 基于证据回答 的 DAG。"""
    from backend.tools.realworld import register_realworld_tools

    registry = register_builtin_tools(ToolRegistry())
    register_realworld_tools(registry)
    planner = RulePlanner(registry, use_real_llm_fallback=False)

    nodes = planner.plan("小米CEO是谁").nodes
    assert [node.tool for node in nodes] == ["web_search", "llm_answer"]
    assert nodes[0].params["query"] == "小米CEO"  # 疑问词已清洗
    assert nodes[1].depends_on == ["t_search"]
    assert nodes[1].params["evidence"] == "{{t_search.output}}"


def test_rule_planner_fallback_strategy():
    """兜底策略可控：强制 mock 或强制真实 LLM，不依赖本机探测结果。"""
    from backend.tools.realworld import register_realworld_tools

    registry = register_builtin_tools(ToolRegistry())
    register_realworld_tools(registry)

    off = RulePlanner(registry, use_real_llm_fallback=False)
    assert off.plan("你好啊").nodes[0].tool == "mock_llm"

    on = RulePlanner(registry, use_real_llm_fallback=True)
    assert on.plan("你好啊").nodes[0].tool == "llm_answer"


def test_critic_rejects_echo_only():
    """兜底节点只回显指令时不能算完成，Critic 应判 FAIL。"""
    from backend.models import TaskResult, WorkflowResult

    result = WorkflowResult(
        workflow_id="wf_echo",
        status=TaskStatus.SUCCEEDED,
        task_results=[
            TaskResult(
                task_id="t_llm",
                status=TaskStatus.SUCCEEDED,
                output={"text": "已处理指令：距离2027年还有多久", "tokens": 11},
            )
        ],
    )
    verdict = CriticAgent().review(result)
    assert verdict.passed is False
    assert any("仅回显" in r for r in verdict.reasons)


def test_critic_rejects_no_evidence():
    """事实问答没拿到可靠证据时，Critic 不能判 PASS 假装完成。"""
    from backend.models import TaskResult, WorkflowResult

    result = WorkflowResult(
        workflow_id="wf_noev",
        status=TaskStatus.SUCCEEDED,
        task_results=[
            TaskResult(
                task_id="t_answer",
                status=TaskStatus.SUCCEEDED,
                output={
                    "answer": "检索源未找到可靠证据，无法回答该问题",
                    "grounded": False,
                },
            )
        ],
    )
    verdict = CriticAgent().review(result)
    assert verdict.passed is False
    assert any("未找到可靠证据" in r for r in verdict.reasons)


def test_rule_planner_weather_intent():
    """天气问句必须走 weather 专用工具，且正确提取城市与天数。"""
    from backend.tools.realworld import register_realworld_tools

    registry = ToolRegistry()
    register_builtin_tools(registry)
    register_realworld_tools(registry)
    planner = RulePlanner(registry, use_real_llm_fallback=False)

    workflow = planner.plan("广州近5天天气")
    assert len(workflow.nodes) == 1
    node = workflow.nodes[0]
    assert node.tool == "weather"
    assert node.params["city"] == "广州"
    assert node.params["days"] == 5

    workflow2 = planner.plan("北京未来3天天气")
    assert workflow2.nodes[0].params == {"city": "北京", "days": 3}


def test_rule_planner_distance_intent():
    """直线距离问句走 distance 精确计算，不落入检索/模型兜底。"""
    from backend.tools.realworld import register_realworld_tools

    registry = ToolRegistry()
    register_builtin_tools(registry)
    register_realworld_tools(registry)
    planner = RulePlanner(registry, use_real_llm_fallback=False)

    for text in (
        "广州到北京直线距离",
        "上海离北京多远",
        "北京和上海相距多少公里",
    ):
        nodes = planner.plan(text).nodes
        assert [n.tool for n in nodes] == ["distance"], text

    workflow = planner.plan("广州到北京直线距离")
    assert set(workflow.nodes[0].params.values()) == {"广州", "北京"}

    # 日期倒计时不能被距离意图误伤
    date_nodes = planner.plan("距离2027年还有多久").nodes
    assert [n.tool for n in date_nodes] == ["date_diff"]


def test_rule_planner_search_and_fallback_use_real_llm():
    """配置真实 LLM 时，检索总结与兜底问答都走真实工具，不用 mock 回显。"""
    from backend.tools.realworld import register_realworld_tools

    registry = ToolRegistry()
    register_builtin_tools(registry)
    register_realworld_tools(registry)
    # 强制启用真实 LLM（不依赖 .env / Ollama 探测）
    planner = RulePlanner(registry, use_real_llm_fallback=True)

    workflow = planner.plan("搜索 AgentFlow 工作流并总结一下")
    tools = [n.tool for n in workflow.nodes]
    assert tools == ["web_search", "llm_answer"], tools
    assert "{{t_search.output}}" in workflow.nodes[1].params["evidence"]
    assert "mock_" not in "".join(tools)

    # 兜底：无匹配意图时直接用 llm_answer 自由回答
    fallback = planner.plan("你好，随便聊聊")
    assert [n.tool for n in fallback.nodes] == ["llm_answer"]
    assert "prompt" not in fallback.nodes[0].params
