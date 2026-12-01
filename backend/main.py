"""AgentFlow FastAPI 应用入口。

启动：
    uvicorn backend.main:app --reload --port 8000

应用工厂模式：所有依赖在 create_app 中一次性装配，
便于测试时注入不同配置或替身（mock planner / registry）。
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .agents.critic import CriticAgent, build_http_reviewer, build_llm_reviewer
from .api.routes import create_router
from .config import settings
from .engine.workflow import WorkflowEngine
from .evaluation.benchmark import Benchmark
from .planner.rule_planner import RulePlanner
from .tools.base import ToolRegistry
from .tools.builtin import register_builtin_tools
from .tools.realworld import register_realworld_tools
from .storage import HistoryStore


def _try_build_langchain_planner(fallback: RulePlanner, registry):
    """可选：配置 LLM 后升级为 LangChain 规划器，失败则保持规则规划器。"""
    if not settings.llm_provider:
        return fallback
    try:
        from .planner.langchain_planner import LangChainPlanner

        llm = _build_llm()
        if llm is not None:
            return LangChainPlanner(llm=llm, fallback=fallback, registry=registry)
    except ImportError:
        pass
    return fallback


def _has_real_llm() -> bool:
    """是否配置了可用的真实 LLM（OpenAI 兼容或本机 Ollama）。"""
    if settings.llm_provider == "ollama":
        return True
    if settings.llm_provider in ("openai", "agnes") and (
        settings.llm_api_key or settings.openai_api_key
    ):
        return True
    # 未显式声明 provider，但给了 base_url + key
    return bool(settings.llm_base_url and settings.llm_api_key)


def _try_build_critic() -> CriticAgent:
    """配置 LLM 时启用模型复核；任何异常都降级为纯规则 Critic。"""
    reviewer = None
    if _has_real_llm():
        # 优先 LangChain 对象（若 langchain-openai 已安装）
        try:
            llm = _build_llm()
            if llm is not None:
                reviewer = build_llm_reviewer(llm)
        except Exception:  # noqa: BLE001 - 缺依赖/模型异常都走 HTTP 通道
            reviewer = None
        # 回退：直接调用当前配置的 LLM（Agnes / Ollama），零新增依赖
        if reviewer is None:
            try:
                from .tools.realworld import _call_llm

                def _critic_call(prompt: str) -> str:
                    text, _ = _call_llm(prompt, settings.llm_model, timeout=30)
                    return text

                reviewer = build_http_reviewer(_critic_call)
            except Exception:  # noqa: BLE001
                reviewer = None
    return CriticAgent(llm_reviewer=reviewer)


def create_app() -> FastAPI:
    """应用工厂。"""
    # 1. 装配核心依赖
    registry: ToolRegistry = register_builtin_tools(ToolRegistry())
    register_realworld_tools(registry)
    engine = WorkflowEngine(registry, max_concurrency=settings.max_concurrency)
    base_planner = RulePlanner(registry)
    planner = _try_build_langchain_planner(base_planner, registry)
    benchmark = Benchmark(registry)
    history = HistoryStore(db_path=settings.db_path)
    critic = _try_build_critic()

    # 2. 创建应用
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="轻量级 AI Agent 工具调度与工作流平台",
        debug=settings.debug,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # 生产环境应收敛为白名单
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["系统"], summary="健康检查")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": settings.app_version}

    # 3. 注册业务路由（依赖通过闭包注入）
    app.include_router(create_router(engine, planner, benchmark, registry, history, critic))

    # 4. 暴露依赖，便于测试
    app.state.registry = registry
    app.state.engine = engine
    app.state.planner = planner
    app.state.critic = critic
    return app


def _build_llm():  # pragma: no cover - 需要外部依赖
    """按配置构造 LangChain LLM（OpenAI / Ollama）。"""
    if settings.llm_provider in ("openai", "agnes") and (
        settings.llm_api_key or settings.openai_api_key
    ):
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.llm_model,
            api_key=settings.llm_api_key or settings.openai_api_key,
            base_url=settings.llm_base_url or None,  # Agnes 等兼容端点
            temperature=0,
        )
    if settings.llm_provider == "ollama":
        from langchain_ollama import OllamaLLM

        return OllamaLLM(model=settings.llm_model, temperature=0)
    return None


app = create_app()
