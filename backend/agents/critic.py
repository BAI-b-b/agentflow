"""Critic Agent：对执行结果做质量复核。

采用「规则兜底 + LLM 复核」两层结构：
    - 规则层是硬约束：失败/跳过节点、空输出、报告质量启发式，稳定、可测、零成本
    - LLM 层做主观判断：结果是否真正完成任务、报告有没有实质内容
    - LLM 不可用或输出异常时自动降级，只保留规则结论，不影响主链路

同步 review() 保持纯规则（向后兼容）；异步 areview() 在配置 LLM 时
追加模型复核。规则失败不会被 LLM 推翻。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..models import TaskResult, TaskStatus, WorkflowResult


_REVIEW_PROMPT = """你是 AgentFlow 的质量复核员。下面是一次工作流执行的结构化结果（JSON）。
请判断结果是否真正完成了任务、有没有明显问题：例如输出为空、结果自相矛盾、报告没有实质内容、失败节点被忽略等。

只输出 JSON，不要输出任何其他文字，格式如下：
{{"passed": true, "reasons": ["具体问题1", "具体问题2"]}}

如果一切正常，passed 设为 true，reasons 返回空数组。

执行结果：
{payload}
"""

Reviewer = Callable[[WorkflowResult], Awaitable[Optional["ReviewVerdict"]]]


def _truncate(value: Any, limit: int = 1200) -> str:
    """把工具输出压成短字符串，避免把超长结果塞进 prompt。"""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text[:limit] + ("…" if len(text) > limit else "")


def _parse_json(text: str) -> Optional[Dict[str, Any]]:
    """从 LLM 输出里解析 JSON，兼容 ```json 代码块包裹。"""
    if not isinstance(text, str):
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, TypeError):
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(cleaned[start : end + 1])
                return data if isinstance(data, dict) else None
            except (json.JSONDecodeError, TypeError):
                return None
        return None


def build_llm_reviewer(llm: Any) -> Optional[Reviewer]:
    """用 LangChain LLM 构造异步评审 callable；缺依赖时返回 None。"""
    try:
        from langchain_core.output_parsers import StrOutputParser
        from langchain_core.prompts import ChatPromptTemplate
    except ImportError:  # pragma: no cover - 可选依赖
        return None

    prompt = ChatPromptTemplate.from_messages([("human", _REVIEW_PROMPT)])
    chain = prompt | llm | StrOutputParser()

    async def reviewer(result: WorkflowResult) -> Optional[ReviewVerdict]:
        payload = {
            "workflow_id": result.workflow_id,
            "status": result.status.value,
            "elapsed_ms": round(result.elapsed_ms, 1),
            "tasks": [
                {
                    "id": r.task_id,
                    "status": r.status.value,
                    "output": _truncate(r.output),
                    "error": r.error,
                }
                for r in result.task_results
            ],
        }
        try:
            text = await chain.ainvoke({"payload": json.dumps(payload, ensure_ascii=False)})
        except Exception:  # noqa: BLE001 - LLM 故障不应阻断主链路
            return None
        data = _parse_json(text)
        if data is None:
            return None
        passed = bool(data.get("passed", True))
        return ReviewVerdict(
            passed=passed,
            reasons=[str(item) for item in (data.get("reasons") or []) if item],
            needs_human=not passed,
        )

    return reviewer


def build_http_reviewer(llm_caller: Callable[[str], str]) -> Optional[Reviewer]:
    """用任意同步文本生成函数构造异步评审 callable（无需 LangChain）。

    llm_caller 接收 prompt、返回模型文本。用于 OpenAI 兼容接口（如 Agnes）
    在未安装 langchain-openai 时仍可启用模型复核。
    """
    import asyncio

    async def reviewer(result: WorkflowResult) -> Optional[ReviewVerdict]:
        payload = {
            "workflow_id": result.workflow_id,
            "status": result.status.value,
            "elapsed_ms": round(result.elapsed_ms, 1),
            "tasks": [
                {
                    "id": r.task_id,
                    "status": r.status.value,
                    "output": _truncate(r.output),
                    "error": r.error,
                }
                for r in result.task_results
            ],
        }
        prompt = _REVIEW_PROMPT.format(
            payload=json.dumps(payload, ensure_ascii=False)
        )
        try:
            text = await asyncio.to_thread(llm_caller, prompt)
        except Exception:  # noqa: BLE001 - LLM 故障不应阻断主链路
            return None
        data = _parse_json(text)
        if data is None:
            return None
        passed = bool(data.get("passed", True))
        return ReviewVerdict(
            passed=passed,
            reasons=[str(item) for item in (data.get("reasons") or []) if item],
            needs_human=not passed,
        )

    return reviewer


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
    """质量复核器：规则硬约束 + 可选 LLM 主观复核。"""

    def __init__(
        self,
        rules: Optional[List[Callable[[WorkflowResult], Optional[str]]]] = None,
        check_report_quality: bool = True,
        min_report_chars: int = 80,
        llm_reviewer: Optional[Reviewer] = None,
    ) -> None:
        self.rules = rules or []
        self.check_report_quality = check_report_quality
        self.min_report_chars = min_report_chars
        self.llm_reviewer = llm_reviewer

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

    @staticmethod
    def _unhandled_echo_rule(result: "WorkflowResult") -> Optional[str]:
        """兜底节点 t_llm 只回显指令，说明没有真正执行任务。"""
        for r in result.task_results:
            if r.task_id != "t_llm" or r.status != TaskStatus.SUCCEEDED:
                continue
            output = r.output
            if isinstance(output, dict):
                text = output.get("text", "")
                if isinstance(text, str) and text.startswith("已处理指令："):
                    return f"{r.task_id}: 指令未被识别，仅回显未执行真实任务"
        return None

    def _rule_review(self, result: WorkflowResult) -> ReviewVerdict:
        """确定性规则复核（硬约束，同步执行）。"""
        reasons: List[str] = []

        failed = [r.task_id for r in result.task_results if r.status == TaskStatus.FAILED]
        if failed:
            reasons.append(f"失败节点: {', '.join(failed)}")

        skipped = [r.task_id for r in result.task_results if r.status == TaskStatus.SKIPPED]
        if skipped:
            reasons.append(f"跳过节点: {', '.join(skipped)}")

        empty = [
            r.task_id
            for r in result.task_results
            if r.status == TaskStatus.SUCCEEDED and not r.output
        ]
        if empty:
            reasons.append(f"成功但输出为空: {', '.join(empty)}")

        if self.check_report_quality:
            quality = self._report_quality_rule(result, self.min_report_chars)
            if quality:
                reasons.append(f"报告质量: {quality}")

        # 兜底节点仅回显指令：说明意图未被识别，不能算真正完成
        echo = self._unhandled_echo_rule(result)
        if echo:
            reasons.append(echo)

        # 事实问答没拿到可靠证据：说明任务没完成，不能判 PASS 假装答对
        for r in result.task_results:
            if (
                r.task_id == "t_answer"
                and r.status == TaskStatus.SUCCEEDED
                and isinstance(r.output, dict)
                and r.output.get("grounded") is False
                and "未找到可靠证据" in str(r.output.get("answer", ""))
            ):
                reasons.append(f"{r.task_id}: 检索源未找到可靠证据，事实问答未完成")
                break

        for rule in self.rules:
            reason = rule(result)
            if reason:
                reasons.append(reason)

        return ReviewVerdict(
            passed=len(reasons) == 0,
            reasons=reasons,
            needs_human=len(reasons) > 0,
        )

    def review(self, result: WorkflowResult) -> ReviewVerdict:
        """同步复核（纯规则），保持向后兼容。"""
        return self._rule_review(result)

    async def areview(self, result: WorkflowResult) -> ReviewVerdict:
        """异步复核：规则 + 可选 LLM；LLM 异常自动降级。"""
        base = self._rule_review(result)
        if self.llm_reviewer is None:
            return base

        llm_verdict: Optional[ReviewVerdict] = None
        try:
            llm_verdict = await self.llm_reviewer(result)
        except Exception:  # noqa: BLE001 - 评测/LLM 异常一律降级
            llm_verdict = None

        if llm_verdict is None:
            return base

        passed = base.passed and llm_verdict.passed
        reasons = list(base.reasons)
        for reason in llm_verdict.reasons:
            if reason and reason not in reasons:
                reasons.append(f"LLM: {reason}")
        if not llm_verdict.passed and not reasons:
            reasons.append("LLM 复核判定不通过")

        return ReviewVerdict(
            passed=passed,
            reasons=reasons,
            needs_human=not passed,
        )
