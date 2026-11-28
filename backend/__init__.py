"""AgentFlow - 轻量级 AI Agent 工具调度与工作流平台。

本包提供 Agent 平台的核心能力：
    - engine: DAG 工作流引擎（依赖解析、并行调度、失败重试）
    - tools: 工具注册中心与内置工具集
    - planner: 任务规划器（规则版 + LangChain 增强版）
    - api: FastAPI 服务接口
    - evaluation: 工具调用评测集

Author: AgentFlow Contributors
License: MIT
"""

__version__ = "0.1.0"
