"""LangChain 增强规划器（可选依赖）。

使用 LangChain 的 LLMChain + 结构化输出，把自然语言指令转成 JSON 工作流。
仅在安装了 langchain 且配置了模型时启用；否则 RulePlanner 自动兜底。

安装：
    pip install langchain langchain-openai   # 或 langchain-community + Ollama

用法：
    planner = LangChainPlanner(llm=ChatOpenAI(model="gpt-4o-mini"))
    workflow = planner.plan("帮我算 (1+2)*3 再统计'hello world'字数")
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from langchain_core.language_models import BaseLanguageModel
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate

from ..models import TaskNode, Workflow
from .rule_planner import RulePlanner

_PLAN_PROMPT = """你是一个任务规划器。请把用户的指令拆解成有序的任务列表（DAG）。
仅输出 JSON，不要输出其他文字。格式：
{{
  "tasks": [
    {{"id": "t1", "tool": "工具名", "params": {{}}, "depends_on": []}}
  ]
}}

可用工具及参数：
{tool_schemas}

用户指令：{instruction}

要求：
1. 每一步的 tool 必须从可用工具中选择；
2. 若某步依赖前一步结果，在 depends_on 中填写前置任务 id，并在 params 中用 {{{{任务id.output}}}} 引用；
3. 最多 10 步。
"""


class LangChainPlanner:
    """基于 LangChain LLMChain 的规划器。"""

    def __init__(
        self,
        llm: BaseLanguageModel,
        fallback: Optional[RulePlanner] = None,
    ) -> None:
        self.llm = llm
        self.fallback = fallback
        self.prompt = ChatPromptTemplate.from_messages(
            [("human", _PLAN_PROMPT)]
        )
        self.chain = self.prompt | llm | StrOutputParser()

    def plan(
        self, instruction: str, context: Optional[Dict[str, Any]] = None
    ) -> Workflow:
        """规划工作流；LLM 输出非法时降级到规则规划器。"""
        tool_schemas = json.dumps(context.get("tool_schemas", []), ensure_ascii=False) if context else "[]"
        try:
            raw = self.chain.invoke(
                {
                    "instruction": instruction,
                    "tool_schemas": tool_schemas,
                }
            )
            data = json.loads(self._strip_code_fence(raw))
            nodes = [
                TaskNode(
                    id=item["id"],
                    tool=item["tool"],
                    params=item.get("params", {}),
                    depends_on=item.get("depends_on", []),
                )
                for item in data.get("tasks", [])
            ]
            if not nodes:
                raise ValueError("LLM 未生成任何任务")
            return Workflow(
                id=f"wf_{uuid.uuid4().hex[:8]}",
                name="LLM 规划工作流",
                description=instruction,
                nodes=nodes,
            )
        except Exception:  # noqa: BLE001 - 任何异常都降级，保证可用性
            if self.fallback is not None:
                return self.fallback.plan(instruction, context)
            raise

    @staticmethod
    def _strip_code_fence(text: str) -> str:
        """剥离 LLM 常见的 ```json ... ``` 代码块围栏。"""
        value = text.strip()
        if value.startswith("```"):
            value = value.split("```", 2)[1]
            if value.lower().startswith("json"):
                value = value[4:]
        return value.strip()
