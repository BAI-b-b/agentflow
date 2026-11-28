"""通用任务调度器。

提供：
    - 并发受控执行（信号量）
    - 超时控制
    - 指数退避重试
    - 结构化调用日志

与 WorkflowEngine 解耦，可独立用于后台任务（如 Celery worker 的本地替身）。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..models import ToolCallRecord


class Scheduler:
    """受并发限制的任务调度器。"""

    def __init__(self, max_concurrency: int = 5) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency 必须 >= 1")
        self.max_concurrency = max_concurrency
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self.logs: List[ToolCallRecord] = []

    async def run(
        self,
        func: Callable[..., Awaitable[Any]],
        *,
        params: Dict[str, Any],
        tool_name: str = "unknown",
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> Any:
        """执行单个任务，返回结果；失败时抛出异常。"""
        last_error: Optional[BaseException] = None
        for attempt in range(max_retries + 1):
            started = time.perf_counter()
            try:
                async with self._semaphore:
                    result = await asyncio.wait_for(
                        func(**params), timeout=timeout_seconds
                    )
                elapsed = (time.perf_counter() - started) * 1000
                self.logs.append(
                    ToolCallRecord(
                        tool=tool_name,
                        params=params,
                        success=True,
                        output=result,
                        elapsed_ms=elapsed,
                    )
                )
                return result
            except BaseException as exc:  # noqa: BLE001 - 统一记录后决定是否重试
                last_error = exc
                elapsed = (time.perf_counter() - started) * 1000
                self.logs.append(
                    ToolCallRecord(
                        tool=tool_name,
                        params=params,
                        success=False,
                        error=str(exc),
                        elapsed_ms=elapsed,
                    )
                )
                if attempt < max_retries:
                    await asyncio.sleep(0.1 * (2**attempt))  # 指数退避
        raise RuntimeError(f"工具 {tool_name} 执行失败（重试 {max_retries} 次）") from last_error

    def clear_logs(self) -> None:
        self.logs.clear()
