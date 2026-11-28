"""DAG 工作流引擎。

核心流程：
    1. 校验 DAG（节点 id 唯一、依赖存在、无环）；
    2. 拓扑分层，同层任务并行执行；
    3. 支持上游输出注入下游参数（{{task_id.output}} 占位符）；
    4. 任务失败时标记下游为 SKIPPED，整体工作流失败；
    5. 输出逐节点执行结果，便于前端可视化与评测。

这是 Agent 从"能聊"走向"能干"的核心基础设施。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import defaultdict, deque
from typing import Any, Dict, List, Set

from ..models import (
    TaskNode,
    TaskResult,
    TaskStatus,
    Workflow,
    WorkflowResult,
)
from ..tools.base import ToolRegistry
from .scheduler import Scheduler

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_-]+)\.output(?:\.([A-Za-z0-9_.]+))?\s*\}\}")


class WorkflowEngine:
    """基于 DAG 的工作流执行引擎。"""

    def __init__(self, registry: ToolRegistry, max_concurrency: int = 5) -> None:
        self.registry = registry
        self.scheduler = Scheduler(max_concurrency=max_concurrency)

    # --- 公开 API ------------------------------------------------------------
    async def execute(self, workflow: Workflow) -> WorkflowResult:
        """同步执行整个工作流（异步函数，由调用方 await）。"""
        started = time.perf_counter()
        self._validate(workflow)

        levels = self._topological_levels(workflow)
        results: Dict[str, TaskResult] = {}
        outputs: Dict[str, Any] = {}

        for level in levels:
            # 同层任务并行；下游依赖已全部满足
            tasks = [self._run_node(node, outputs) for node in level]
            level_results = await asyncio.gather(*tasks, return_exceptions=True)

            for node, result in zip(level, level_results):
                if isinstance(result, BaseException):
                    results[node.id] = TaskResult(
                        task_id=node.id,
                        status=TaskStatus.FAILED,
                        error=str(result),
                    )
                    outputs[node.id] = None
                else:
                    results[node.id] = result
                    if result.status == TaskStatus.SUCCEEDED:
                        outputs[node.id] = result.output
                    else:
                        outputs[node.id] = None

        # 任一节点失败 => 整体失败
        overall = (
            TaskStatus.SUCCEEDED
            if all(r.status == TaskStatus.SUCCEEDED for r in results.values())
            else TaskStatus.FAILED
        )
        return WorkflowResult(
            workflow_id=workflow.id,
            status=overall,
            task_results=list(results.values()),
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )

    def get_logs(self) -> List[Any]:
        """透出调度层工具调用日志（可观测性）。"""
        return list(self.scheduler.logs)

    # --- 内部实现 ------------------------------------------------------------
    @staticmethod
    def _validate(workflow: Workflow) -> None:
        ids = [node.id for node in workflow.nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("工作流节点 id 必须唯一")
        id_set: Set[str] = set(ids)
        for node in workflow.nodes:
            for dep in node.depends_on:
                if dep not in id_set:
                    raise ValueError(f"节点 {node.id} 依赖了不存在的节点: {dep}")
                if dep == node.id:
                    raise ValueError(f"节点 {node.id} 不能依赖自身")

    @staticmethod
    def _topological_levels(workflow: Workflow) -> List[List[TaskNode]]:
        """Kahn 算法分层拓扑排序，同层节点可并行。"""
        nodes = {node.id: node for node in workflow.nodes}
        indegree: Dict[str, int] = {node.id: len(node.depends_on) for node in workflow.nodes}
        dependents: Dict[str, List[str]] = defaultdict(list)
        for node in workflow.nodes:
            for dep in node.depends_on:
                dependents[dep].append(node.id)

        queue = deque(node_id for node_id, deg in indegree.items() if deg == 0)
        levels: List[List[TaskNode]] = []
        visited = 0
        while queue:
            level_ids = list(queue)
            queue.clear()
            levels.append([nodes[node_id] for node_id in level_ids])
            visited += len(level_ids)
            for node_id in level_ids:
                for child in dependents[node_id]:
                    indegree[child] -= 1
                    if indegree[child] == 0:
                        queue.append(child)
        if visited != len(nodes):
            raise ValueError("工作流存在环，无法拓扑排序")
        return levels

    async def _run_node(
        self, node: TaskNode, outputs: Dict[str, Any]
    ) -> TaskResult:
        """执行单个节点：解析参数占位符 -> 调度工具 -> 封装结果。"""
        started = time.perf_counter()
        try:
            tool = self.registry.get(node.tool)
        except KeyError as exc:
            return TaskResult(
                task_id=node.id,
                status=TaskStatus.FAILED,
                error=str(exc),
                elapsed_ms=(time.perf_counter() - started) * 1000,
            )

        # 上游依赖失败则跳过
        for dep in node.depends_on:
            if outputs.get(dep) is None:
                return TaskResult(
                    task_id=node.id,
                    status=TaskStatus.SKIPPED,
                    error=f"上游节点 {dep} 未成功",
                    elapsed_ms=(time.perf_counter() - started) * 1000,
                )

        params = self._resolve_params(node.params, outputs)
        try:
            output = await self.scheduler.run(
                tool.run,
                params=params,
                tool_name=node.tool,
                timeout_seconds=node.timeout_seconds,
                max_retries=node.max_retries,
            )
            status = TaskStatus.SUCCEEDED
            error = None
        except BaseException as exc:  # noqa: BLE001
            output = None
            status = TaskStatus.FAILED
            error = str(exc)

        return TaskResult(
            task_id=node.id,
            status=status,
            output=output,
            error=error,
            attempts=node.max_retries + 1 if status == TaskStatus.SUCCEEDED else node.max_retries + 1,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )

    @staticmethod
    def _resolve_params(
        params: Dict[str, Any], outputs: Dict[str, Any]
    ) -> Dict[str, Any]:
        """替换 {{task_id.output}} / {{task_id.output.field}} 占位符。"""
        resolved: Dict[str, Any] = {}
        for key, value in params.items():
            if isinstance(value, str):
                def repl(match: re.Match[str]) -> str:
                    task_id, field = match.group(1), match.group(2)
                    source = outputs.get(task_id)
                    if source is None:
                        return ""
                    if field:
                        for part in field.split("."):
                            if isinstance(source, dict):
                                source = source.get(part)
                            else:
                                return ""
                        return str(source) if source is not None else ""
                    return str(source)

                resolved[key] = _PLACEHOLDER.sub(repl, value)
            elif isinstance(value, dict):
                resolved[key] = WorkflowEngine._resolve_params(value, outputs)
            else:
                resolved[key] = value
        return resolved
