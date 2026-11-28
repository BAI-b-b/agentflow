"""REST API 路由。

接口一览：
    GET  /health                      健康检查
    GET  /api/v1/tools                列出工具及其 Function Calling Schema
    POST /api/v1/plan                 仅规划，不执行（便于前端预览 DAG）
    POST /api/v1/agent/run            端到端：规划 + 执行 + Critic 复核 + 落库
    POST /api/v1/workflows/run        直接执行自定义 DAG
    GET  /api/v1/evaluation           运行工具评测集
    GET  /api/v1/history              执行历史列表
    GET  /api/v1/history/{id}         单次执行详情
    GET  /api/v1/history/stats/summary 执行统计
    POST /api/v1/apps/repo-doctor     仓库体检应用
"""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from ..agents.critic import CriticAgent
from ..engine.workflow import WorkflowEngine
from ..evaluation.benchmark import Benchmark
from ..models import AgentRequest, AgentResponse, TaskNode, Workflow
from ..planner.rule_planner import RulePlanner
from ..storage import HistoryStore
from ..tools.base import ToolRegistry


class WorkflowRunRequest(BaseModel):
    """直接执行自定义工作流的请求体。"""

    workflow_id: str = "custom"
    nodes: List[TaskNode] = Field(default_factory=list)
    name: str = "自定义工作流"


class RepoDoctorRequest(BaseModel):
    """仓库体检请求。"""

    path: str = Field(..., description="本地仓库路径")
    run_tests: bool = Field(default=True, description="是否运行 pytest")


def create_router(
    engine: WorkflowEngine,
    planner: RulePlanner,
    benchmark: Benchmark,
    registry: ToolRegistry,
    history: HistoryStore,
    critic: CriticAgent,
) -> APIRouter:
    """工厂函数：注入依赖，返回配置好的路由。

    registry / history / critic 独立传入，避免与 planner 实现耦合。
    """
    router = APIRouter(prefix="/api/v1", tags=["AgentFlow"])

    @router.get("/tools", summary="列出可用工具")
    async def list_tools() -> List[Dict[str, Any]]:
        return registry.list_schemas()

    @router.post("/plan", summary="仅规划工作流（不执行）")
    async def plan(request: AgentRequest) -> Workflow:
        try:
            return planner.plan(request.instruction, request.context)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/agent/run", response_model=Dict[str, Any], summary="端到端运行 Agent")
    async def agent_run(request: AgentRequest) -> Dict[str, Any]:
        workflow = planner.plan(request.instruction, request.context)
        engine.scheduler.clear_logs()
        result = await engine.execute(workflow)
        verdict = await critic.areview(result)
        history.save(
            workflow,
            result,
            instruction=request.instruction,
            verdict=verdict.to_dict(),
        )
        response = AgentResponse(
            plan=workflow,
            result=result,
            logs=list(engine.get_logs()),
            message="执行完成" if result.succeeded else "执行失败，请查看任务结果",
        )
        payload = response.model_dump(mode="json")
        payload["verdict"] = verdict.to_dict()
        return payload

    @router.post("/workflows/run", summary="直接执行自定义 DAG")
    async def run_workflow(request: WorkflowRunRequest) -> Dict[str, Any]:
        workflow = Workflow(
            id=request.workflow_id,
            name=request.name,
            nodes=request.nodes,
        )
        try:
            engine.scheduler.clear_logs()
            result = await engine.execute(workflow)
            verdict = await critic.areview(result)
            history.save(workflow, result, verdict=verdict.to_dict())
            return {
                "workflow": workflow.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
                "logs": [log.model_dump(mode="json") for log in engine.get_logs()],
                "verdict": verdict.to_dict(),
            }
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

    @router.get("/evaluation", summary="运行工具评测集")
    async def evaluation() -> Dict[str, Any]:
        report = await benchmark.run()
        return report.model_dump(mode="json")

    @router.get("/history", summary="执行历史列表")
    async def list_history(limit: int = 20) -> List[Dict[str, Any]]:
        return history.list(limit=limit)

    @router.get("/history/stats/summary", summary="执行统计")
    async def history_stats() -> Dict[str, Any]:
        return history.stats()

    @router.get("/history/{execution_id}", summary="单次执行详情")
    async def get_history(execution_id: int) -> Dict[str, Any]:
        data = history.get(execution_id)
        if data is None:
            raise HTTPException(status_code=404, detail="执行记录不存在")
        return data

    @router.post("/apps/repo-doctor", summary="仓库体检应用")
    async def repo_doctor(request: RepoDoctorRequest) -> Dict[str, Any]:
        from pathlib import Path

        if not Path(request.path).exists():
            raise HTTPException(status_code=400, detail=f"路径不存在: {request.path}")
        # 复用 apps 中的实现（同步函数放到线程池，避免阻塞事件循环）
        import asyncio

        from apps.repo_doctor import run_doctor

        result = await asyncio.to_thread(
            run_doctor, request.path, request.run_tests, history
        )
        return result

    return router
