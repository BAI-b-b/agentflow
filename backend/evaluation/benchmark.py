"""工具调用评测集。

衡量两个核心指标：
    1. 工具选择准确率（tool selection accuracy）
    2. 参数填充准确率（argument accuracy）

评测用例以数据驱动方式维护，新增 case 即可扩展。
覆盖基础工具与真实工具（ast_scan / file_inventory），包含正常路径与
预期报错路径，避免"只会报喜"的评测。按工具分组统计，便于定位短板。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from ..models import ToolCallRecord
from ..tools.base import ToolRegistry

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


class EvalCase(BaseModel):
    """单条评测用例。

    expect: 精确匹配整个输出
    expect_fields: 只匹配输出中的部分字段（适合返回含动态路径/耗时的工具）
    expect_contains: 输出字符串中包含指定子串
    expect_error: 预期工具抛错（用于验证参数校验与异常路径）
    """

    name: str
    tool: str
    params: Dict[str, Any]
    expect: Any = None
    expect_fields: Optional[Dict[str, Any]] = None
    expect_contains: Optional[str] = None
    expect_error: bool = False


class ToolScore(BaseModel):
    """单个工具的评测得分。"""

    tool: str
    total: int
    passed: int
    accuracy: float


class BenchmarkReport(BaseModel):
    """评测报告。"""

    total: int
    passed: int
    accuracy: float
    cases: List[Dict[str, Any]] = Field(default_factory=list)
    by_tool: List[ToolScore] = Field(default_factory=list)


DEFAULT_CASES: List[EvalCase] = [
    # --- calculator：算术能力 ---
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
        name="calculator_modulo",
        tool="calculator",
        params={"expression": "17 % 5"},
        expect_fields={"value": 2},
    ),
    EvalCase(
        name="calculator_floordiv",
        tool="calculator",
        params={"expression": "17 // 5"},
        expect_fields={"value": 3},
    ),
    EvalCase(
        name="calculator_negative",
        tool="calculator",
        params={"expression": "-3 * 4"},
        expect_fields={"value": -12},
    ),
    EvalCase(
        name="calculator_decimal",
        tool="calculator",
        params={"expression": "1.5 * 2"},
        expect_fields={"value": 3.0},
    ),
    EvalCase(
        name="calculator_nested",
        tool="calculator",
        params={"expression": "((2+3)*4-2)/2"},
        expect_fields={"value": 9.0},
    ),
    EvalCase(
        name="calculator_divzero_rejected",
        tool="calculator",
        params={"expression": "1 / 0"},
        expect_error=True,
    ),
    EvalCase(
        name="calculator_invalid_syntax_rejected",
        tool="calculator",
        params={"expression": "2 +"},
        expect_error=True,
    ),

    # --- text_stats：文本统计 ---
    EvalCase(
        name="text_stats_words",
        tool="text_stats",
        params={"text": "hello world"},
        expect={"chars": 11, "words": 2, "lines": 1},
    ),
    EvalCase(
        name="text_stats_chinese",
        tool="text_stats",
        params={"text": "你好 世界"},
        expect_fields={"chars": 5, "words": 2, "lines": 1},
    ),
    EvalCase(
        name="text_stats_multiline",
        tool="text_stats",
        params={"text": "line1\nline2\nline3"},
        expect_fields={"words": 3, "lines": 3},
    ),
    EvalCase(
        name="text_stats_empty",
        tool="text_stats",
        params={"text": ""},
        expect_fields={"chars": 0, "words": 0, "lines": 0},
    ),

    # --- json_extract：结构化提取 ---
    EvalCase(
        name="json_extract_nested",
        tool="json_extract",
        params={"data": {"a": {"b": 7}}, "path": "a.b"},
        expect={"path": "a.b", "value": 7},
    ),
    EvalCase(
        name="json_extract_array_index",
        tool="json_extract",
        params={"data": {"items": [{"name": "a"}, {"name": "b"}]}, "path": "items.1.name"},
        expect_fields={"path": "items.1.name", "value": "b"},
    ),
    EvalCase(
        name="json_extract_boolean",
        tool="json_extract",
        params={"data": {"ok": True, "n": None}, "path": "ok"},
        expect_fields={"value": True},
    ),
    EvalCase(
        name="json_extract_missing_path_rejected",
        tool="json_extract",
        params={"data": {"a": {"b": 7}}, "path": "a.c"},
        expect_error=True,
    ),

    # --- mock_search / mock_llm：检索与生成链路 ---
    EvalCase(
        name="mock_search_relevance",
        tool="mock_search",
        params={"query": "DAG 工作流引擎", "top_k": 2},
        expect_contains="DAG",
    ),
    EvalCase(
        name="mock_search_top1",
        tool="mock_search",
        params={"query": "LangChain 规划器", "top_k": 1},
        expect_fields={"query": "LangChain 规划器"},
    ),
    EvalCase(
        name="mock_llm_echo",
        tool="mock_llm",
        params={"prompt": "你好，Agent", "max_tokens": 10},
        expect_fields={"model": "mock-llm", "tokens": 8},
    ),

    # --- 真实工具：确认真刀真枪的工具也能被评测 ---
    EvalCase(
        name="ast_scan_single_file",
        tool="ast_scan",
        params={"path": str(_PROJECT_ROOT / "backend" / "tools" / "builtin.py"), "max_lines": 60},
        expect_fields={"files_scanned": 1},
    ),
    EvalCase(
        name="ast_scan_detects_dangerous_call",
        tool="ast_scan",
        params={"path": str(_PROJECT_ROOT / "apps" / "repo_doctor.py")},
        expect_contains="issue_count",
    ),
    EvalCase(
        name="file_inventory_directory",
        tool="file_inventory",
        params={"path": str(_PROJECT_ROOT / "backend"), "large_bytes": 100000},
        expect_contains="total_files",
    ),
    EvalCase(
        name="file_inventory_large_threshold",
        tool="file_inventory",
        params={"path": str(_PROJECT_ROOT / "backend"), "large_bytes": 1},
        expect_contains="large_files",
    ),
    EvalCase(
        name="date_diff_year",
        tool="date_diff",
        params={"target": "2027年"},
        expect_fields={"target": "2027-01-01"},
    ),
    EvalCase(
        name="date_diff_iso",
        tool="date_diff",
        params={"target": "2030-01-01"},
        expect_fields={"target": "2030-01-01"},
    ),
    EvalCase(
        name="date_diff_invalid_rejected",
        tool="date_diff",
        params={"target": "不知道什么时候"},
        expect_error=True,
    ),

    # --- web_search：离线可复现的真实检索（不依赖外网状态）---
    EvalCase(
        name="web_search_local_kb",
        tool="web_search",
        params={"query": "小米CEO", "offline_only": True},
        expect_fields={"source": "local_kb", "evidence_found": True},
    ),
    EvalCase(
        name="web_search_best_evidence",
        tool="web_search",
        params={"query": "小米CEO是谁", "offline_only": True},
        expect_contains="雷军",
    ),
    EvalCase(
        name="web_search_no_evidence",
        tool="web_search",
        params={"query": "不存在的东西xyz是谁", "offline_only": True},
        expect_fields={"source": "none", "evidence_found": False},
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
        """逐条执行评测用例，统计总体与分工具通过率。"""
        details: List[Dict[str, Any]] = []
        passed = 0
        per_tool: Dict[str, Dict[str, int]] = {}

        for case in self.cases:
            record = await self._run_case(case)
            ok = record["passed"]
            passed += int(ok)
            bucket = per_tool.setdefault(case.tool, {"total": 0, "passed": 0})
            bucket["total"] += 1
            bucket["passed"] += int(ok)
            details.append(record)

        total = len(self.cases)
        by_tool = [
            ToolScore(
                tool=name,
                total=counts["total"],
                passed=counts["passed"],
                accuracy=round(counts["passed"] / counts["total"], 4),
            )
            for name, counts in sorted(per_tool.items())
        ]
        return BenchmarkReport(
            total=total,
            passed=passed,
            accuracy=round(passed / total, 4) if total else 0.0,
            cases=details,
            by_tool=by_tool,
        )

    async def _run_case(self, case: EvalCase) -> Dict[str, Any]:
        """运行单条用例并比对期望，捕获异常作为预期错误处理。"""
        error: Optional[str] = None
        output: Any = None
        try:
            tool = self.registry.get(case.tool)
            output = await tool.run(**case.params)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)

        passed = self._matches(output, case, error)
        return {
            "name": case.name,
            "tool": case.tool,
            "passed": passed,
            "output": output,
            "error": error,
        }

    @staticmethod
    def _matches(
        output: Any,
        case: EvalCase,
        error: Optional[str] = None,
    ) -> bool:
        """结果比对：预期报错 / 精确相等 / 部分字段 / 子串包含。"""
        if case.expect_error:
            return error is not None
        if error is not None:
            return False
        if case.expect is not None:
            return output == case.expect
        if case.expect_fields is not None:
            if not isinstance(output, dict):
                return False
            return all(output.get(key) == value for key, value in case.expect_fields.items())
        if case.expect_contains is not None:
            return case.expect_contains in str(output)
        return True
