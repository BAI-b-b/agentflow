"""工具基类与注册中心。

设计要点：
    1. 装饰器 @tool 零侵入注册，便于扩展新工具；
    2. 统一参数校验与 JSON Schema 生成，对接 LLM Function Calling；
    3. 同步 / 异步工具统一封装，引擎侧只感知 async 接口。
"""

from __future__ import annotations

import asyncio
import inspect
from functools import wraps
from typing import Any, Awaitable, Callable, Dict, List, Optional

from pydantic import BaseModel, Field, create_model

from ..models import ToolParameter


class BaseTool(BaseModel):
    """工具元数据 + 执行入口。

    实际逻辑存放在 registry 的 callable 中，BaseTool 只负责描述与 Schema。
    """

    name: str
    description: str
    parameters: List[ToolParameter] = Field(default_factory=list)
    callable: Callable[..., Any] = Field(exclude=True)
    is_async: bool = False

    def build_schema(self) -> Dict[str, Any]:
        """生成 OpenAI Function Calling 兼容的 parameters schema。"""
        properties: Dict[str, Any] = {}
        required: List[str] = []
        for param in self.parameters:
            properties[param.name] = {
                "type": param.type,
                "description": param.description,
            }
            if param.default is not None:
                properties[param.name]["default"] = param.default
            if param.required:
                required.append(param.name)
        return {
            "type": "object",
            "properties": properties,
            "required": required,
        }

    def to_openai_function(self) -> Dict[str, Any]:
        """输出可直接交给 LLM 的 function 定义。"""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.build_schema(),
        }

    async def run(self, **kwargs: Any) -> Any:
        """统一异步执行入口，内置参数校验。"""
        # 必填参数检查
        for param in self.parameters:
            if param.required and param.name not in kwargs:
                raise ValueError(f"缺少必填参数: {param.name}")
        result = self.callable(**kwargs)
        if inspect.isawaitable(result):
            return await result
        # CPU / IO 密集的同步工具放到线程池，避免阻塞事件循环
        return await asyncio.to_thread(lambda: result)


class ToolRegistry:
    """工具注册中心（单例由 main 层持有，按应用生命周期注入）。"""

    def __init__(self) -> None:
        self._tools: Dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"工具已存在: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool:
        if name not in self._tools:
            raise KeyError(f"未注册的工具: {name}")
        return self._tools[name]

    def list_tools(self) -> List[BaseTool]:
        return list(self._tools.values())

    def list_schemas(self) -> List[Dict[str, Any]]:
        return [tool.to_openai_function() for tool in self._tools.values()]

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)


def tool(
    name: str,
    description: str = "",
    parameters: Optional[List[ToolParameter]] = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """函数式工具注册装饰器。

    用法：
        @tool("add", "两数相加", [...])
        def add(a: int, b: int) -> int:
            return a + b
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        base_tool = BaseTool(
            name=name,
            description=description or (func.__doc__ or "").strip(),
            parameters=parameters or [],
            callable=func,
            is_async=inspect.iscoroutinefunction(func),
        )
        func.__agentflow_tool__ = base_tool  # type: ignore[attr-defined]
        return func

    return decorator


def as_tool(func: Callable[..., Any]) -> BaseTool:
    """从被 @tool 装饰的函数中取出 BaseTool 实例。"""
    tool_obj = getattr(func, "__agentflow_tool__", None)
    if tool_obj is None:
        raise ValueError(f"{func.__name__} 未使用 @tool 装饰")
    return tool_obj


def build_pydantic_model(tool_obj: BaseTool) -> type[BaseModel]:
    """根据工具参数生成一个 Pydantic 模型，用于严格入参校验。"""
    fields: Dict[str, Any] = {}
    for param in tool_obj.parameters:
        default = ... if param.required else (param.default or None)
        fields[param.name] = (param.type, Field(default, description=param.description))
    return create_model(f"{tool_obj.name}_Input", **fields)
