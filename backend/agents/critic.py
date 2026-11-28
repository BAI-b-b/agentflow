"""Critic Agent：对执行结果做质量复核。

真实项目里 Critic 不是"再问一次 LLM"，而是基于规则的确定性检查：
    - 工作流是否有失败/跳过节点
    - 输出是否为空或明显异常
    - 关键指标是否达标（由应用定义）

通过则返回 PASS，否则给出具体理由，供人工介入。
这种设计比"LLM 自我点评"稳定得多，也更容易写测试。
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
    """确定性质量复核器。"""

    def __init__(self, rules: Optional[List[Callable[[WorkflowResult], Optional[str]]]] = None) -> None:
        self.rules = rules or []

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

        # 应用自定义规则
        for rule in self.rules:
            reason = rule(result)
            if reason:
                reasons.append(reason)

        return ReviewVerdict(
            passed=len(reasons) == 0,
            reasons=reasons,
            needs_human=len(reasons) > 0,
        )
