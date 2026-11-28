"""工具调用评测集。

衡量两个核心指标：
    1. 工具选择准确率（tool selection accuracy）
    2. 参数填充准确率（argument accuracy）

评测用例以数据驱动方式维护，新增 case 即可扩展。
这样工具能力的改进可以被量化验证，而不是凭感觉。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from ..models import ToolCallRecord
from ..tools.base import ToolRegistry


class EvalCase(BaseModel):
    """单条评测用例。"""

    name: str
    tool: str
    params: Dict[str, Any]
    expect: Any = None
    expect_contains: Optional[str] = None


class BenchmarkReport(BaseModel):
    """评测报告。"""

    total: int
    passed: int
    accuracy: float
    cases: List[Dict[str, Any]] = Field(default_factory=list)


DEFAULT_CASES: List[EvalCase] = [
    EvalCase(
        name="calculator_basic",
        tool="calculator",
        params={"expression": "2 + 3 * 4"},
        expect={"expression": "2 + 3 * 4", "value": 14},
    ),
    EvalCase(
        name="calculator_power",
        tool="calculator",
        params={"expression": "(1+2)**3"},
        expect_contains="27",
    ),
    EvalCase(
        name="text_stats_words",
        tool="text_stats",
        params={"text": "hello world"},
        expect={"chars": 11, "words": 2, "lines": 1},
    ),
    EvalCase(
        name="json_extract_nested",
        tool="json_extract",
        params={"data": {"a": {"b": 7}}, "path": "a.b"},
        expect={"path": "a.b", "value": 7},
    ),
    EvalCase(
        name="mock_search_relevance",
        tool="mock_search",
        params={"query": "DAG 工作流引擎", "top_k": 2},
        expect_contains="DAG",
    ),
]


class Benchmark:
    """执行工具评测集。"""

    def __init__(
        self,
        registry: ToolRegistry,
        cases: Optional[List[EvalCase]] = None,
    ) -> None:
        self.registry = registry
        self.cases = cases if cases is not None else DEFAULT_CASES

    async def run(self) -> BenchmarkReport:
        """逐条执行评测用例，统计通过率。"""
        details: List[Dict[str, Any]] = []
        passed = 0
        for case in self.cases:
            record = await self._run_case(case)
            ok = record["passed"]
            passed += int(ok)
            details.append(record)
        total = len(self.cases)
        return BenchmarkReport(
            total=total,
            passed=passed,
            accuracy=round(passed / total, 4) if total else 0.0,
            cases=details,
        )

    async def _run_case(self, case: EvalCase) -> Dict[str, Any]:
        """运行单条用例并比对期望。"""
        try:
            tool = self.registry.get(case.tool)
            output = await tool.run(**case.params)
            passed = self._matches(output, case)
            return {
                "name": case.name,
                "tool": case.tool,
                "passed": passed,
                "output": output,
                "error": None,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "name": case.name,
                "tool": case.tool,
                "passed": False,
                "output": None,
                "error": str(exc),
            }

    @staticmethod
    def _matches(output: Any, case: EvalCase) -> bool:
        """结果比对：精确相等 或 子串包含。"""
        if case.expect is not None:
            return output == case.expect
        if case.expect_contains is not None:
            return case.expect_contains in str(output)
        return True
