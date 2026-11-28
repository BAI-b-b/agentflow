"""核心数据模型。

使用 Pydantic v2 定义统一的领域模型，供引擎、工具、API 层共享，
保证类型安全与序列化一致性。PEP8 命名规范。
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    """任务节点执行状态。"""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class ToolParameter(BaseModel):
    """工具参数描述（用于自动生成 OpenAI Function Calling Schema）。"""

    name: str
    type: str = "string"
    description: str = ""
    required: bool = True
    default: Optional[Any] = None


class TaskNode(BaseModel):
    """工作流中的一个任务节点。

    depends_on 声明前置节点 id，引擎据此构建 DAG 并做拓扑排序。
    """

    id: str
    tool: str = Field(..., description="要调用的工具名称")
    params: Dict[str, Any] = Field(default_factory=dict)
    depends_on: List[str] = Field(default_factory=list)
    max_retries: int = Field(default=2, ge=0, le=5)
    timeout_seconds: float = Field(default=30.0, gt=0)


class Workflow(BaseModel):
    """一个完整的工作流定义（DAG）。"""

    id: str
    name: str = ""
    description: str = ""
    nodes: List[TaskNode] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TaskResult(BaseModel):
    """单个任务节点的执行结果。"""

    task_id: str
    status: TaskStatus
    output: Any = None
    error: Optional[str] = None
    attempts: int = 0
    elapsed_ms: float = 0.0


class WorkflowResult(BaseModel):
    """整个工作流的执行结果。"""

    workflow_id: str
    status: TaskStatus
    task_results: List[TaskResult] = Field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def succeeded(self) -> bool:
        return self.status == TaskStatus.SUCCEEDED


class ToolCallRecord(BaseModel):
    """工具调用日志（用于可观测性与评测）。"""

    tool: str
    params: Dict[str, Any]
    success: bool
    output: Any = None
    error: Optional[str] = None
    elapsed_ms: float = 0.0
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AgentRequest(BaseModel):
    """Agent 运行请求。"""

    instruction: str = Field(..., min_length=1, description="用户的自然语言指令")
    context: Dict[str, Any] = Field(default_factory=dict)
    max_tasks: int = Field(default=20, ge=1, le=100)


class AgentResponse(BaseModel):
    """Agent 运行响应。"""

    plan: Workflow
    result: WorkflowResult
    logs: List[ToolCallRecord] = Field(default_factory=list)
    message: str = ""
