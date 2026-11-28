"""Critic Agent：对执行结果做确定性质量复核。

Critic 不是"再问一次 LLM"，而是可组合的规则检查：
    - 工作流是否有失败/跳过节点
    - 输出是否为空或明显异常
    - 报告类输出是否具备基本质量（长度、结构、非空占位）
    - 关键指标是否达标（由应用传入自定义规则）

通过则返回 PASS，否则给出具体理由，供人工介入。
规则式复核稳定、可测、零成本；需要主观评价时可在 rules 中注入
一个基于 LLM 的 callable（实现相同签名即可），平台不锁定评审方式。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..models import TaskResult, TaskStatus, WorkflowResult


@dataclass
class ReviewVerdict:
    """复核结论。"""

    passed: bool
    reasons: List[str] = field(default_factory=list)
    needs_human: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "reasons": self.reasons,
            "needs_human": self.needs_human,
        }


class CriticAgent:
    """确定性质量复核器，规则可组合、可扩展为 LLM 评审。"""

    def __init__(
        self,
        rules: Optional[List[Callable[[WorkflowResult], Optional[str]]]] = None,
        check_report_quality: bool = True,
        min_report_chars: int = 80,
    ) -> None:
        self.rules = rules or []
        self.check_report_quality = check_report_quality
        self.min_report_chars = min_report_chars

    @staticmethod
    def _report_quality_rule(result: "WorkflowResult", min_chars: int) -> Optional[str]:
        """启发式检查报告类输出：有内容、有结构、不是空模板。"""
        problems: List[str] = []
        for r in result.task_results:
            if r.status != TaskStatus.SUCCEEDED or not isinstance(r.output, dict):
                continue
            markdown = r.output.get("markdown")
            if not isinstance(markdown, str):
                continue  # 非报告类输出，跳过
            if len(markdown) < min_chars:
                problems.append(f"{r.task_id}: 报告过短（{len(markdown)} < {min_chars} 字符）")
            if "#" not in markdown:
                problems.append(f"{r.task_id}: 报告缺少标题结构")
            if "N/A" == markdown.strip():
                problems.append(f"{r.task_id}: 报告是空模板")
        return "；".join(problems) if problems else None

    def review(self, result: WorkflowResult) -> ReviewVerdict:
        reasons: List[str] = []

        # 内置规则 1：失败节点
        failed = [r.task_id for r in result.task_results if r.status == TaskStatus.FAILED]
        if failed:
            reasons.append(f"失败节点: {', '.join(failed)}")

        # 内置规则 2：跳过节点
        skipped = [r.task_id for r in result.task_results if r.status == TaskStatus.SKIPPED]
        if skipped:
            reasons.append(f"跳过节点: {', '.join(skipped)}")

        # 内置规则 3：输出为空
        empty = [
            r.task_id
            for r in result.task_results
            if r.status == TaskStatus.SUCCEEDED and not r.output
        ]
        if empty:
            reasons.append(f"成功但输出为空: {', '.join(empty)}")

        # 内置规则 4：报告质量启发式
        if self.check_report_quality:
            quality = self._report_quality_rule(result, self.min_report_chars)
            if quality:
                reasons.append(f"报告质量: {quality}")

        # 自定义规则（可注入 LLM 评审等）
        for rule in self.rules:
            reason = rule(result)
            if reason:
                reasons.append(reason)

        return ReviewVerdict(
            passed=len(reasons) == 0,
            reasons=reasons,
            needs_human=len(reasons) > 0,
        )
