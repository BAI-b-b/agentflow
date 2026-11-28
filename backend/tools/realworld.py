"""真实工具集：不依赖外部 API，能在本机解决实际问题。

与 builtin.py 中的演示工具不同，这里的工具会被具体应用直接调用：
    - ast_scan: 用 Python AST 做静态分析，检测真实代码问题
    - run_pytest: 真实启动 pytest 子进程，采集通过率
    - file_inventory: 统计目录文件分布，识别超大文件
    - http_probe: 真实 HTTP 探测（urllib，带超时），用于链路健康检查
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

from .base import tool
from ..models import ToolParameter


@tool(
    name="ast_scan",
    description="用 AST 扫描 Python 文件，检测裸 except、eval、print 调试残留、超长函数等真实问题。",
    parameters=[
        ToolParameter(name="path", type="string", description="目标目录或 .py 文件路径"),
        ToolParameter(name="max_lines", type="integer", description="函数行数告警阈值", required=False, default=60),
    ],
)
def ast_scan(path: str, max_lines: int = 60) -> Dict[str, Any]:
    """真实静态分析：返回问题列表，不是模拟数据。"""
    target = Path(path).resolve()
    if not target.exists():
        raise FileNotFoundError(f"路径不存在: {target}")

    files = [target] if target.is_file() else sorted(target.rglob("*.py"))
    issues: List[Dict[str, Any]] = []
    scanned = 0

    for file_path in files:
        try:
            source = file_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(file_path))
        except (SyntaxError, UnicodeDecodeError) as exc:
            issues.append({
                "file": str(file_path),
                "line": 0,
                "rule": "syntax-error",
                "message": str(exc),
            })
            continue

        scanned += 1
        for node in ast.walk(tree):
            # 裸 except:
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                issues.append({
                    "file": str(file_path),
                    "line": node.lineno,
                    "rule": "bare-except",
                    "message": "裸 except 会吞掉 KeyboardInterrupt/SystemExit",
                })
            # eval/exec 调用
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in ("eval", "exec"):
                    issues.append({
                        "file": str(file_path),
                        "line": node.lineno,
                        "rule": "dangerous-call",
                        "message": f"检测到 {node.func.id}() 调用",
                    })
            # print 调试残留
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "print":
                    issues.append({
                        "file": str(file_path),
                        "line": node.lineno,
                        "rule": "debug-print",
                        "message": "生产代码中残留 print()",
                    })
            # 超长函数
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = (node.end_lineno or node.lineno) - node.lineno
                if length > max_lines:
                    issues.append({
                        "file": str(file_path),
                        "line": node.lineno,
                        "rule": "long-function",
                        "message": f"函数 {node.name} 共 {length} 行，超过阈值 {max_lines}",
                    })

    return {
        "path": str(target),
        "files_scanned": scanned,
        "issue_count": len(issues),
        "issues": issues[:200],  # 防止输出爆炸
    }


@tool(
    name="run_pytest",
    description="真实运行 pytest，返回通过数与失败详情。",
    parameters=[
        ToolParameter(name="path", type="string", description="测试目录或文件"),
        ToolParameter(name="timeout", type="integer", description="超时秒数", required=False, default=120),
    ],
)
def run_pytest(path: str, timeout: int = 120) -> Dict[str, Any]:
    """启动真实 pytest 进程，解析输出。"""
    target = Path(path).resolve()
    if not target.exists():
        raise FileNotFoundError(f"测试路径不存在: {target}")

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", str(target), "-q", "--no-header"],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(target.parent if target.is_file() else target),
        )
    except subprocess.TimeoutExpired:
        return {"passed": False, "error": f"pytest 超时（{timeout}s）", "elapsed_ms": (time.perf_counter() - started) * 1000}

    output = (proc.stdout or "") + (proc.stderr or "")
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    summary = lines[-1] if lines else ""

    return {
        "passed": proc.returncode == 0,
        "returncode": proc.returncode,
        "summary": summary,
        "tail": lines[-12:],
        "elapsed_ms": (time.perf_counter() - started) * 1000,
    }


@tool(
    name="file_inventory",
    description="统计目录文件分布与超大文件，用于仓库体检。",
    parameters=[
        ToolParameter(name="path", type="string", description="目标目录"),
        ToolParameter(name="large_bytes", type="integer", description="大文件阈值", required=False, default=100000),
    ],
)
def file_inventory(path: str, large_bytes: int = 100000) -> Dict[str, Any]:
    target = Path(path).resolve()
    if not target.is_dir():
        raise NotADirectoryError(f"不是目录: {target}")

    ext_count: Dict[str, int] = {}
    large_files: List[Dict[str, Any]] = []
    total = 0
    for file_path in target.rglob("*"):
        if not file_path.is_file():
            continue
        # 跳过常见垃圾目录
        if any(part in {".git", "__pycache__", "node_modules", ".pytest_cache"} for part in file_path.parts):
            continue
        total += 1
        ext = file_path.suffix or "(无扩展名)"
        ext_count[ext] = ext_count.get(ext, 0) + 1
        try:
            size = file_path.stat().st_size
            if size >= large_bytes:
                large_files.append({"file": str(file_path.relative_to(target)), "bytes": size})
        except OSError:
            pass

    return {
        "path": str(target),
        "total_files": total,
        "by_extension": dict(sorted(ext_count.items(), key=lambda x: -x[1])[:15]),
        "large_files": large_files[:20],
    }


@tool(
    name="http_probe",
    description="真实 HTTP GET 探测，返回状态码、响应头与正文，用于健康检查或抓取页面内容。",
    parameters=[
        ToolParameter(name="url", type="string", description="探测地址"),
        ToolParameter(name="timeout", type="number", description="超时秒数", required=False, default=5.0),
        ToolParameter(name="max_bytes", type="integer", description="最多读取的正文字节数，默认 65536；0 表示不读取正文", required=False, default=65536),
    ],
)
def http_probe(url: str, timeout: float = 5.0, max_bytes: int = 65536) -> Dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        raise ValueError("url 必须以 http:// 或 https:// 开头")
    if max_bytes < 0:
        raise ValueError("max_bytes 不能为负数")
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = resp.read(max_bytes) if max_bytes else b""
            headers = {k: v for k, v in list(resp.headers.items())[:20]}
            payload: Dict[str, Any] = {
                "url": url,
                "status": resp.status,
                "content_type": resp.headers.get("Content-Type", ""),
                "bytes_read": len(body),
                "truncated": max_bytes > 0 and len(body) >= max_bytes,
                "headers": headers,
                "elapsed_ms": (time.perf_counter() - started) * 1000,
            }
            # 仅当内容是文本时附上正文片段，避免二进制乱码
            if body and "text/" in resp.headers.get("Content-Type", ""):
                payload["body_sample"] = body.decode(resp.headers.get_content_charset() or "utf-8", errors="replace")[:2000]
            return payload
    except urllib.error.HTTPError as exc:
        return {"url": url, "status": exc.code, "error": str(exc), "elapsed_ms": (time.perf_counter() - started) * 1000}
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "status": 0, "error": str(exc), "elapsed_ms": (time.perf_counter() - started) * 1000}


@tool(
    name="date_diff",
    description="计算从今天到目标日期还有多少天，支持 2027年 / 2027-01-01 / 2027年1月1日 / 1月1日。",
    parameters=[
        ToolParameter(name="target", type="string", description="目标日期文本"),
    ],
)
def date_diff(target: str) -> Dict[str, Any]:
    """真实日期差计算：不回显指令，给出可读的倒计时结果。"""
    today = date.today()
    text = target.strip()

    # 2027年1月1日 / 2027-01-01 / 2027/1/1
    match = re.search(r"(\d{4})\s*[年\-/]\s*(\d{1,2})\s*[月\-/]\s*(\d{1,2})", text)
    if match:
        target_date = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    else:
        # 2027年 / 2027
        match = re.search(r"(\d{4})\s*年?", text)
        if match:
            target_date = date(int(match.group(1)), 1, 1)
        else:
            # 1月1日（默认今年，已过则顺延到明年）
            match = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日?", text)
            if not match:
                raise ValueError(f"无法识别日期: {target}")
            month, day = int(match.group(1)), int(match.group(2))
            target_date = date(today.year, month, day)
            if target_date < today:
                target_date = date(today.year + 1, month, day)

    days = (target_date - today).days
    return {
        "target": target_date.isoformat(),
        "today": today.isoformat(),
        "days": days,
        "description": (
            f"距离 {target_date.isoformat()} 还有 {days} 天"
            if days > 0
            else f"{target_date.isoformat()} 已过去 {-days} 天" if days < 0
            else f"就是今天：{target_date.isoformat()}"
        ),
    }


@tool(
    name="llm_answer",
    description="用本机 Ollama 模型回答自然语言问题（需 Ollama 服务在 11434 端口运行）。",
    parameters=[
        ToolParameter(name="question", type="string", description="问题文本"),
        ToolParameter(
            name="model", type="string", description="Ollama 模型名",
            required=False, default="deepseek-r1:1.5b",
        ),
    ],
)
def llm_answer(question: str, model: str = "deepseek-r1:1.5b") -> Dict[str, Any]:
    """本机 Ollama 真实推理：兜底回答规则未覆盖的自然语言问题。"""
    payload = json.dumps(
        {"model": model, "prompt": f"请简洁准确地回答问题：{question}", "stream": False},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    # 绕过环境变量代理，直连本机 Ollama
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=60) as resp:
            data = json.load(resp)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Ollama 调用失败: {exc}") from exc
    return {
        "question": question,
        "answer": (data.get("response") or "").strip(),
        "model": model,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    }


def register_realworld_tools(registry) -> None:
    """把真实工具注册到注册中心。"""
    from .base import as_tool

    for func in (
        ast_scan, run_pytest, file_inventory, http_probe, date_diff, llm_answer,
    ):
        registry.register(as_tool(func))
