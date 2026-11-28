"""任务规划模块：自然语言 -> 可执行 DAG 工作流。"""

from .rule_planner import RulePlanner

__all__ = ["RulePlanner"]

try:  # LangChain 为可选增强，未安装不影响核心运行
    from .langchain_planner import LangChainPlanner  # noqa: F401

    __all__.append("LangChainPlanner")
except ImportError:  # pragma: no cover
    pass
