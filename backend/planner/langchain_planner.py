"""LangChain 增强规划器（可选依赖）。

使用 LangChain 的 LLMChain + 结构化输出，把自然语言指令转成 JSON 工作流。
仅在安装了 langchain 且配置了模型时启用；否则 RulePlanner 自动兜底。

安装（按需选一）：
    pip install langchain-openai              # OpenAI
    pip install langchain-ollama              # 本地 Ollama，推荐

用法：
    planner = LangChainPlanner(llm=ChatOpenAI(model="gpt-4o-mini"))
    # 或本地模型：
    from langchain_ollama import OllamaLLM
    planner = LangChainPlanner(llm=OllamaLLM(model="deepseek-r1:1.5b"))
    workflow = planner.plan("帮我算 (1+2)*3 再统计'hello world'字数")

已用 deepseek-r1:1.5b 验证真实调用：能解析出 calculator + text_stats + 依赖节点。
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
4. 选对工具（重要）：查询天气/气温用 weather，不要用 http_probe 抓网页；
   计算日期间隔用 date_diff；计算两个城市的直线距离/相距多远用 distance，
   不要用检索或模型估算距离；查人物/实体事实用 web_search + llm_answer；
   http_probe 只用于探测某个 URL 的 HTTP 状态，不用于回答问题。
5. 禁止使用 mock_search / mock_llm：它们是离线演示用的回显工具，不产生真实答案。
   检索总结一律用 web_search + llm_answer；开放问答直接用 llm_answer。
   llm_answer 的 params 只接受 question 和可选的 evidence（引用 web_search 输出），
   不要传 prompt / max_tokens 等参数。
"""


class LangChainPlanner:
    """基于 LangChain LLMChain 的规划器。"""

    def __init__(
        self,
        llm: BaseLanguageModel,
        fallback: Optional[RulePlanner] = None,
        registry: Optional[Any] = None,
    ) -> None:
        self.llm = llm
        self.fallback = fallback
        self.registry = registry
        self.prompt = ChatPromptTemplate.from_messages(
            [("human", _PLAN_PROMPT)]
        )
        self.chain = self.prompt | llm | StrOutputParser()

    def _normalize_tool_name(self, name: str) -> str:
        """把 LLM 输出的工具名（可能是中文别名）映射到注册表真实工具名。

        小模型常把 calculator 写成"计算器"等，这里做容错，避免整条工作流失败。
        """
        if self.registry is None:
            return name
        try:
            valid = [tool.name for tool in self.registry.list_tools()]
        except Exception:  # noqa: BLE001
            return name
        if name in valid:
            return name
        # 工具描述里包含 LLM 给出的名字，或反过来包含，则视为同一个工具
        for tool in self.registry.list_tools():
            desc = (tool.description or "").lower()
            if name.lower() in desc or desc in name.lower():
                return tool.name
        return name

    def plan(
        self, instruction: str, context: Optional[Dict[str, Any]] = None
    ) -> Workflow:
        """规划工作流；LLM 输出非法时降级到规则规划器。"""
        # 优先用调用方传入的 schema；没有则从注册表自动读取真实工具列表。
        # 关键：LLM 必须看到真实工具名，否则会自己编出"计算器"这类中文别名，导致执行失败。
        schemas = (context or {}).get("tool_schemas")
        if not schemas and self.registry is not None:
            try:
                schemas = [
                    {
                        "name": t.name,
                        "description": t.description,
                        "parameters": [p.model_dump() for p in t.parameters],
                    }
                    for t in self.registry.list_tools()
                ]
            except Exception:  # noqa: BLE001
                schemas = []
        tool_schemas = json.dumps(schemas or [], ensure_ascii=False)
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
                    tool=self._normalize_tool_name(item["tool"]),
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
