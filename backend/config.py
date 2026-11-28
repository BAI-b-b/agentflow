"""应用配置（12-factor：环境变量优先）。"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """全局配置。所有字段均可通过环境变量覆盖。"""

    app_name: str = "AgentFlow"
    app_version: str = "0.1.0"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    max_concurrency: int = 5
    # 可选：配置 LLM 后启用 LangChainPlanner
    llm_provider: str = ""  # "openai" | "ollama" | ""
    llm_model: str = "gpt-4o-mini"
    openai_api_key: str = ""
    db_path: str = "agentflow.db"  # 执行历史 SQLite 路径（容器内可挂载卷）

    @classmethod
    def from_env(cls) -> "Settings":
        """从环境变量构造配置。"""
        return cls(
            app_name=os.getenv("AGENTFLOW_APP_NAME", "AgentFlow"),
            app_version=os.getenv("AGENTFLOW_VERSION", "0.1.0"),
            debug=os.getenv("AGENTFLOW_DEBUG", "0") == "1",
            host=os.getenv("AGENTFLOW_HOST", "0.0.0.0"),
            port=int(os.getenv("AGENTFLOW_PORT", "8000")),
            max_concurrency=int(os.getenv("AGENTFLOW_MAX_CONCURRENCY", "5")),
            llm_provider=os.getenv("AGENTFLOW_LLM_PROVIDER", ""),
            llm_model=os.getenv("AGENTFLOW_LLM_MODEL", "gpt-4o-mini"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            db_path=os.getenv("AGENTFLOW_DB_PATH", "agentflow.db"),
        )


settings = Settings.from_env()
