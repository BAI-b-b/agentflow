"""应用配置（12-factor：环境变量优先）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv() -> None:
    """把项目根目录 .env 的键值对注入 os.environ（零依赖）。

    只填未设置的变量，显式导出的环境变量优先（12-factor）。
    """
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    """全局配置。所有字段均可通过环境变量覆盖。"""

    app_name: str = "AgentFlow"
    app_version: str = "0.1.0"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    max_concurrency: int = 5
    # 可选：配置 LLM 后启用 LangChainPlanner / Critic LLM 复核
    # llm_provider: "openai" | "agnes" | "ollama" | ""
    #   - 留空但配置了 llm_base_url + llm_api_key 时，按 OpenAI 兼容接口处理
    #   - 显式 "ollama" 可强制本机模型，忽略 OpenAI 兼容配置
    llm_provider: str = ""
    llm_base_url: str = ""  # OpenAI 兼容端点，如 https://api.agnes-ai.cn/v1
    llm_api_key: str = ""  # 从 AGENTFLOW_LLM_API_KEY / AGNES_API_KEY / OPENAI_API_KEY 读取
    llm_model: str = "gpt-4o-mini"
    openai_api_key: str = ""  # 兼容旧配置；等价于 llm_api_key
    db_path: str = "agentflow.db"  # 执行历史 SQLite 路径（容器内可挂载卷）

    @classmethod
    def from_env(cls) -> "Settings":
        """从环境变量构造配置（.env 仅作缺省补充）。"""
        _load_dotenv()
        return cls(
            app_name=os.getenv("AGENTFLOW_APP_NAME", "AgentFlow"),
            app_version=os.getenv("AGENTFLOW_VERSION", "0.1.0"),
            debug=os.getenv("AGENTFLOW_DEBUG", "0") == "1",
            host=os.getenv("AGENTFLOW_HOST", "0.0.0.0"),
            port=int(os.getenv("AGENTFLOW_PORT", "8000")),
            max_concurrency=int(os.getenv("AGENTFLOW_MAX_CONCURRENCY", "5")),
            llm_provider=os.getenv("AGENTFLOW_LLM_PROVIDER", ""),
            llm_base_url=os.getenv("AGENTFLOW_LLM_BASE_URL", "").rstrip("/"),
            llm_api_key=(
                os.getenv("AGENTFLOW_LLM_API_KEY", "")
                or os.getenv("AGNES_API_KEY", "")
                or os.getenv("OPENAI_API_KEY", "")
            ),
            llm_model=os.getenv("AGENTFLOW_LLM_MODEL", "gpt-4o-mini"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            db_path=os.getenv("AGENTFLOW_DB_PATH", "agentflow.db"),
        )


settings = Settings.from_env()
