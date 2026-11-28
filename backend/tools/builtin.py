"""内置工具集。

覆盖 JD 中"工具能力建设"与"评测集"方向的示例工具：
    - calculator: 安全算术表达式求值（禁用 eval）
    - text_stats: 文本统计
    - json_extract: 从 JSON 路径提取值
    - mock_search: 模拟检索（离线可跑，真实场景替换为检索 API）
    - mock_llm: 模拟 LLM 调用（真实场景替换为大模型 API）
    - http_get: 真实 HTTP 请求（可选依赖 httpx）
"""

from __future__ import annotations

import ast
import operator
import re
from typing import Any, Dict

from .base import ToolRegistry, tool
from ..models import ToolParameter


# --- 安全表达式求值：仅允许算术节点 -----------------------------------------
_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError("表达式含不支持的语法，仅允许数字与 + - * / ** % // 运算")


@tool(
    name="calculator",
    description="安全计算算术表达式，例如 '2 + 3 * 4' 或 '(1+2)**3'。",
    parameters=[
        ToolParameter(name="expression", type="string", description="算术表达式")
    ],
)
def calculator(expression: str) -> Dict[str, Any]:
    """不调用 eval 的安全计算器。"""
    tree = ast.parse(expression, mode="eval")
    value = _safe_eval(tree)
    return {"expression": expression, "value": value}


@tool(
    name="text_stats",
    description="统计文本字符数、词数与行数。",
    parameters=[ToolParameter(name="text", type="string", description="待统计文本")],
)
def text_stats(text: str) -> Dict[str, Any]:
    return {
        "chars": len(text),
        "words": len(re.findall(r"\b\w+\b", text)),
        "lines": len(text.splitlines()),
    }


@tool(
    name="json_extract",
    description="按点分路径从 JSON 字典中提取值，例如 'a.b.0'。",
    parameters=[
        ToolParameter(name="data", type="object", description="JSON 对象"),
        ToolParameter(name="path", type="string", description="点分路径"),
    ],
)
def json_extract(data: Dict[str, Any], path: str) -> Dict[str, Any]:
    current: Any = data
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise KeyError(f"路径不存在: {path}")
    return {"path": path, "value": current}


@tool(
    name="mock_search",
    description="离线模拟知识库检索，返回带分数的文档片段。",
    parameters=[
        ToolParameter(name="query", type="string", description="检索词"),
        ToolParameter(name="top_k", type="integer", description="返回条数", required=False, default=3),
    ],
)
def mock_search(query: str, top_k: int = 3) -> Dict[str, Any]:
    """演示用检索：真实项目应替换为向量库 / 搜索引擎调用。"""
    corpus = [
        "AgentFlow 是一个基于 FastAPI 的 AI Agent 工具调度平台。",
        "DAG 工作流引擎支持任务依赖解析、并行调度与失败重试。",
        "工具注册中心通过装饰器注册工具，自动生成 Function Calling Schema。",
        "LangChain 规划器可将自然语言指令拆解为多步骤任务。",
        "评测集用于衡量工具选择准确率与参数填充准确率。",
    ]
    keywords = set(re.findall(r"\w+", query.lower()))
    scored = []
    for doc in corpus:
        score = sum(1 for kw in keywords if kw in doc.lower())
        scored.append({"text": doc, "score": score})
    scored.sort(key=lambda item: item["score"], reverse=True)
    return {"query": query, "results": scored[:top_k]}


@tool(
    name="mock_llm",
    description="离线模拟 LLM 文本生成，便于无 API Key 环境下演示链路。",
    parameters=[
        ToolParameter(name="prompt", type="string", description="提示词"),
        ToolParameter(name="max_tokens", type="integer", description="最大 token 数", required=False, default=128),
    ],
)
def mock_llm(prompt: str, max_tokens: int = 128) -> Dict[str, Any]:
    summary = prompt.strip().replace("\n", " ")[:max_tokens]
    return {"model": "mock-llm", "text": f"已处理指令：{summary}", "tokens": len(summary)}


def register_builtin_tools(registry: ToolRegistry) -> ToolRegistry:
    """把全部内置工具注册到指定注册中心。"""
    from .base import as_tool

    for func in (calculator, text_stats, json_extract, mock_search, mock_llm):
        registry.register(as_tool(func))
    return registry
