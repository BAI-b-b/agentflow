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
