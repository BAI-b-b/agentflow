"""规则规划器（零依赖、离线可跑）。

通过意图识别将自然语言指令拆解为 DAG。设计目的：
    1. 无 API Key 环境下也能完整演示平台链路；
    2. 作为 LangChainPlanner 的降级兜底（fallback）；
    3. 展示"自然语言 -> 复杂自动化任务"的转换思路。

真实项目中可替换为 LLM 规划 + 校验器（校验生成 DAG 的合法性）。
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from ..models import TaskNode, Workflow
from ..tools.base import ToolRegistry


class RulePlanner:
    """基于关键词模板的任务规划器。"""

    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry

    def plan(
        self, instruction: str, context: Optional[Dict[str, Any]] = None
    ) -> Workflow:
        """将指令解析为工作流。"""
        context = context or {}
        nodes: List[TaskNode] = []
        text = instruction.strip()

        # 意图 1：算术计算
        expr_match = re.search(r"计算|算一下|等于多少|evaluate|calculate", text, re.I)
        if expr_match:
            expression = self._extract_expression(text)
            if expression:
                nodes.append(
                    TaskNode(
                        id="t_calc",
                        tool="calculator",
                        params={"expression": expression},
                    )
                )

        # 意图 2：文本统计
        if re.search(r"统计|字数|词数|行数|stats", text, re.I):
            target = context.get("text") or self._extract_quoted(text) or text
            nodes.append(
                TaskNode(id="t_stats", tool="text_stats", params={"text": target})
            )

        # 意图 3：检索 + 总结（构建有依赖的 DAG）
        if re.search(r"搜索|检索|查找|search|总结|归纳", text, re.I):
            query = self._extract_quoted(text) or text
            nodes.append(
                TaskNode(
                    id="t_search",
                    tool="mock_search",
                    params={"query": query, "top_k": 3},
                )
            )
            nodes.append(
                TaskNode(
                    id="t_summary",
                    tool="mock_llm",
                    params={
                        "prompt": "请总结以下检索结果：{{t_search.output}}",
                        "max_tokens": 200,
                    },
                    depends_on=["t_search"],
                )
            )

        # 兜底：至少生成一个 mock_llm 节点，保证任意指令可执行
        if not nodes:
            nodes.append(
                TaskNode(
                    id="t_llm",
                    tool="mock_llm",
                    params={"prompt": text, "max_tokens": 256},
                )
            )

        return Workflow(
            id=f"wf_{uuid.uuid4().hex[:8]}",
            name="自动规划工作流",
            description=instruction,
            nodes=nodes,
        )

    @staticmethod
    def _extract_quoted(text: str) -> Optional[str]:
        """提取引号内的内容（支持中英文引号）。"""
        match = re.search(r"[\"“'‘]([^\"”'’]+)[\"”'’]", text)
        return match.group(1).strip() if match else None

    @staticmethod
    def _extract_expression(text: str) -> Optional[str]:
        """提取算术表达式，去除常见的中文量词后缀。"""
        cleaned = re.sub(r"计算|算一下|等于多少|是多少|的结果|evaluate|calculate", "", text, flags=re.I)
        cleaned = cleaned.strip(" 。.,，？?")
        # 仅保留数字与运算符，避免把自然语言塞进表达式
        expr = "".join(ch for ch in cleaned if ch.isdigit() or ch in "+-*/()%^ ")
        return expr.strip() or None
