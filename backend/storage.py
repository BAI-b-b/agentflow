"""执行历史持久化（SQLite，零外部依赖）。

每次工作流执行都落库，提供查询接口，便于回溯、统计与问题定位。
这是 Agent 平台"上线后可观测、可追溯"的基础设施。
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .models import Workflow, WorkflowResult


@contextmanager
def _connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    """连接上下文：退出时先提交事务，再关闭句柄（Windows 必需）。"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


class HistoryStore:
    """轻量历史存储。用 sqlite3 标准库，无需 Redis/MySQL 即可跑。"""

    def __init__(self, db_path: str = "agentflow.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with _connection(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS executions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id TEXT NOT NULL,
                    workflow_name TEXT,
                    instruction TEXT,
                    status TEXT NOT NULL,
                    elapsed_ms REAL,
                    plan_json TEXT,
                    result_json TEXT,
                    verdict_json TEXT,
                    created_at REAL NOT NULL
                )
                """
            )

    def save(
        self,
        workflow: Workflow,
        result: WorkflowResult,
        instruction: str = "",
        verdict: Optional[Dict[str, Any]] = None,
    ) -> int:
        with _connection(self.db_path) as conn:
            cursor = conn.execute(
                """
                INSERT INTO executions
                (workflow_id, workflow_name, instruction, status, elapsed_ms,
                 plan_json, result_json, verdict_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workflow.id,
                    workflow.name,
                    instruction,
                    result.status.value,
                    result.elapsed_ms,
                    json.dumps(workflow.model_dump(mode="json"), ensure_ascii=False),
                    json.dumps(result.model_dump(mode="json"), ensure_ascii=False),
                    json.dumps(verdict, ensure_ascii=False) if verdict else None,
                    time.time(),
                ),
            )
            return int(cursor.lastrowid)

    def list(self, limit: int = 20) -> List[Dict[str, Any]]:
        with _connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, workflow_id, workflow_name, instruction,
                       status, elapsed_ms, created_at
                FROM executions ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, execution_id: int) -> Optional[Dict[str, Any]]:
        with _connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM executions WHERE id = ?", (execution_id,)
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        for key in ("plan_json", "result_json", "verdict_json"):
            if data.get(key):
                data[key] = json.loads(data[key])
        return data

    def close(self) -> None:
        """释放底层连接（Windows 下避免文件句柄占用）。"""
        # 当前实现每次操作都新建连接并在 with 块结束时提交；
        # 这里保留显式接口，便于未来切换为长连接池时统一关闭。
        pass

    def stats(self) -> Dict[str, Any]:
        with _connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS succeeded,
                       AVG(elapsed_ms) AS avg_ms
                FROM executions
                """
            ).fetchone()
        return {
            "total": row["total"] or 0,
            "succeeded": row["succeeded"] or 0,
            "avg_elapsed_ms": round(row["avg_ms"] or 0, 2),
        }
