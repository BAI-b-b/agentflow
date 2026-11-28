"""工具系统单元测试。"""

import pytest

from backend.tools.base import ToolRegistry, as_tool
from backend.tools.builtin import (
    calculator,
    json_extract,
    mock_search,
    register_builtin_tools,
    text_stats,
)


@pytest.fixture()
def registry() -> ToolRegistry:
    return register_builtin_tools(ToolRegistry())


def test_calculator_security():
    """安全计算器：拒绝非法语法。"""
    assert as_tool(calculator).callable("2 + 3 * 4")["value"] == 14
    with pytest.raises(ValueError):
        as_tool(calculator).callable("__import__('os')")


def test_text_stats():
    result = as_tool(text_stats).callable("hello world")
    assert result == {"chars": 11, "words": 2, "lines": 1}


def test_json_extract():
    result = as_tool(json_extract).callable({"a": {"b": 7}}, "a.b")
    assert result["value"] == 7
    with pytest.raises(KeyError):
        as_tool(json_extract).callable({}, "a.b")


def test_registry_schemas(registry):
    tools = registry.list_tools()
    assert len(tools) == 5
    schemas = registry.list_schemas()
    assert any(s["name"] == "calculator" for s in schemas)
    calc_schema = next(s for s in schemas if s["name"] == "calculator")
    assert calc_schema["parameters"]["required"] == ["expression"]


@pytest.mark.asyncio
async def test_tool_async_run(registry):
    tool = registry.get("calculator")
    result = await tool.run(expression="(1+2)**3")
    assert result["value"] == 27


def test_http_probe_max_bytes_validation():
    """http_probe 的 max_bytes 参数可配置，拒绝负数。"""
    from backend.tools.realworld import http_probe

    with pytest.raises(ValueError):
        as_tool(http_probe).callable("http://example.com", max_bytes=-1)
    # schema 中应包含 max_bytes 参数
    params = {p.name for p in as_tool(http_probe).parameters}
    assert "max_bytes" in params


def test_date_diff_tool():
    """date_diff 真实计算日期差，不是回显指令。"""
    from backend.tools.realworld import date_diff

    out = as_tool(date_diff).callable("2027年")
    assert out["target"] == "2027-01-01"
    assert isinstance(out["days"], int)
    assert "距离" in out["description"] or "已过去" in out["description"]

    out2 = as_tool(date_diff).callable("2030-01-01")
    assert out2["target"] == "2030-01-01"
    with pytest.raises(ValueError):
        as_tool(date_diff).callable("不知道什么时候")


def test_web_search_local_kb():
    """离线语料确定性命中：证据句能直接回答问题，不依赖外网。"""
    from backend.tools.realworld import web_search

    out = as_tool(web_search).callable("小米CEO", offline_only=True)
    assert out["source"] == "local_kb"
    assert out["evidence_found"] is True
    assert "雷军" in out["best_evidence"]
    assert "首席执行官" in out["best_evidence"]
    assert out["results"][0]["url"].startswith("https://")


def test_web_search_no_evidence():
    """没有证据时明确标记，不假装答对。"""
    from backend.tools.realworld import web_search

    out = as_tool(web_search).callable("不存在的东西xyz是谁", offline_only=True)
    assert out["source"] == "none"
    assert out["evidence_found"] is False
    assert out["best_evidence"] == ""


def test_evidence_sentences_downweight_news():
    """新闻/时间线句降权后，定义句才能排到最前。"""
    from backend.tools.realworld import _evidence_sentences, _fact_keywords

    keywords = _fact_keywords("小米CEO是谁")
    text = (
        "2026年4月，小米CEO雷军在当年北京车展上预告了小米YU7 GT的一些信息。"
        "雷军是小米集团的创始人、董事长兼首席执行官（CEO）。"
    )
    hits = _evidence_sentences(text, keywords)
    assert hits
    assert "首席执行官" in hits[0]
    assert "YU7" not in hits[0]


def test_coerce_evidence_literal():
    """工作流用 str(dict) 注入证据，必须能还原成 dict；纯文本也兼容。"""
    from backend.tools.realworld import _coerce_evidence

    ev = {"source": "local_kb", "best_evidence": "雷军是小米CEO", "evidence_found": True}
    back = _coerce_evidence(str(ev))
    assert back["source"] == "local_kb"
    assert back["evidence_found"] is True
    assert _coerce_evidence("雷军是小米CEO")["best_evidence"] == "雷军是小米CEO"


def test_llm_answer_no_evidence():
    """没有可靠证据时不调用模型，诚实拒绝，grounded=False。"""
    from backend.tools.realworld import llm_answer

    out = as_tool(llm_answer).callable(
        "某冷门问题", evidence={"evidence_found": False, "best_evidence": ""}
    )
    assert "未找到可靠证据" in out["answer"]
    assert out["grounded"] is False
    assert out["elapsed_ms"] == 0
