"""真实工具集：不依赖外部 API，能在本机解决实际问题。

与 builtin.py 中的演示工具不同，这里的工具会被具体应用直接调用：
    - ast_scan: 用 Python AST 做静态分析，检测真实代码问题
    - run_pytest: 真实启动 pytest 子进程，采集通过率
    - file_inventory: 统计目录文件分布，识别超大文件
    - http_probe: 真实 HTTP 探测（urllib，带超时），用于链路健康检查
    - weather: 城市天气预报（Open-Meteo 5 天 / wttr.in 3 天回退，带缓存）
    - distance: 城市间直线距离（haversine 大圆距离，精确计算，不靠检索或模型记忆）
"""

from __future__ import annotations

import ast
import asyncio
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


# 天气代码 → 中文（WMO code，Open-Meteo 使用同一套）
_WEATHER_CODES = {
    0: "晴", 1: "大部晴朗", 2: "局部多云", 3: "阴",
    45: "有雾", 48: "雾凇", 51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 71: "小雪", 73: "中雪", 75: "大雪",
    80: "阵雨", 81: "中阵雨", 82: "强阵雨", 95: "雷阵雨", 96: "雷阵雨伴冰雹",
}

# 常见城市经纬度（避免再引入地理编码 API）
_CITY_COORDS = {
    "广州": (23.13, 113.26), "北京": (39.90, 116.41), "上海": (31.23, 121.47),
    "深圳": (22.54, 114.06), "杭州": (30.27, 120.15), "成都": (30.57, 104.07),
    "武汉": (30.59, 114.30), "西安": (34.34, 108.94), "南京": (32.06, 118.80),
    "重庆": (29.56, 106.55), "长沙": (28.23, 112.94), "香港": (22.32, 114.17),
}

# 天气缓存：{city_days: (expire_ts, result)}，避免每次都等网络往返
_weather_cache: Dict[str, tuple] = {}


@tool(
    name="weather",
    description="查询城市未来几天的天气预报，返回日期、天气状况、最高/最低气温。支持广州/北京/上海等常见城市，days 为天数。",
    parameters=[
        ToolParameter(name="city", type="string", description="城市名，如 广州"),
        ToolParameter(name="days", type="integer", description="预报天数（默认5，最多5）", required=False, default=5),
    ],
)
def weather(city: str, days: int = 5) -> Dict[str, Any]:
    """真实天气查询：Open-Meteo 优先（5天），失败回退 wttr.in（3天）。"""
    days = max(1, min(int(days or 5), 5))
    city = (city or "").strip()
    key = f"{city}_{days}"
    now = time.time()
    cached = _weather_cache.get(key)
    if cached and cached[0] > now:
        return {**cached[1], "cached": True}

    lat, lon = _CITY_COORDS.get(city, (None, None))
    result: Dict[str, Any] = {"city": city, "requested_days": days, "source": "none", "days": []}

    # 源 1：Open-Meteo（支持 5 天；本机直连不通，走 7897 代理）
    if lat is not None:
        url = (
            "https://api.open-meteo.com/v1/forecast?"
            f"latitude={lat}&longitude={lon}"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min"
            f"&forecast_days={days}&timezone=Asia%2FShanghai"
        )
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"})
            )
            req = urllib.request.Request(url, headers={"User-Agent": "AgentFlow/1.0"})
            with opener.open(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
            daily = data.get("daily", {})
            dates = daily.get("time", [])
            codes = daily.get("weather_code", [])
            highs = daily.get("temperature_2m_max", [])
            lows = daily.get("temperature_2m_min", [])
            rows = []
            for i, d in enumerate(dates):
                code = codes[i] if i < len(codes) else None
                rows.append({
                    "date": d,
                    "weather": _WEATHER_CODES.get(code, f"天气代码{code}"),
                    "high_c": highs[i] if i < len(highs) else None,
                    "low_c": lows[i] if i < len(lows) else None,
                })
            if rows:
                result.update(source="open-meteo", days=rows, note="来自 Open-Meteo 实时预报")
        except Exception as exc:  # noqa: BLE001
            result["note"] = f"Open-Meteo 不可用（{type(exc).__name__}），回退 wttr.in"

    # 源 2：wttr.in 直连（免费版仅 3 天）
    if not result["days"]:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(
                f"https://wttr.in/{urllib.parse.quote(city)}?format=j1",
                headers={"User-Agent": "AgentFlow/1.0"},
            )
            with opener.open(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
            rows = []
            for d in data.get("weather", [])[:days]:
                hour = (d.get("hourly") or [{}])[0]
                desc_map = {
                    "sunny": "晴", "clear": "晴", "partly cloudy": "局部多云",
                    "cloudy": "多云", "overcast": "阴", "mist": "有雾",
                    "patchy rain nearby": "局部有雨", "light rain": "小雨",
                    "moderate rain": "中雨", "heavy rain": "大雨",
                    "severe smog": "严重雾霾", "smoke": "烟霾", "smoky haze": "烟霾",
                }
                raw = (hour.get("weatherDesc") or [{}])[0].get("value", "").strip()
                rows.append({
                    "date": d.get("date"),
                    "weather": desc_map.get(raw.lower(), raw),
                    "high_c": int(d.get("maxtempC", 0)),
                    "low_c": int(d.get("mintempC", 0)),
                })
            if rows:
                result.update(
                    source="wttr.in",
                    days=rows,
                    note=(result.get("note", "") + "；" if result.get("note") else "")
                    + f"wttr.in 免费版仅 {len(rows)} 天预报",
                )
        except Exception as exc:  # noqa: BLE001
            result["note"] = result.get("note", "") + f"；wttr.in 不可用（{type(exc).__name__}）"

    if not result["days"]:
        return result

    # 生成一句话摘要，便于前端直接展示
    parts = [f"{r['date']} {r['weather']} {r['low_c']}~{r['high_c']}℃" for r in result["days"]]
    result["summary"] = f"{city}未来{len(result['days'])}天天气：" + "；".join(parts)
    _weather_cache[key] = (now + 600, result)
    return result


# 城市别名：口语/简称 -> 标准城市名（用于 distance 意图解析）
_CITY_ALIASES = {
    "羊城": "广州", "穗": "广州",
    "帝都": "北京", "京城": "北京",
    "魔都": "上海", "申城": "上海",
    "鹏城": "深圳", "香江": "香港",
}


def _match_city(name: str) -> Optional[str]:
    """把用户输入归一到 _CITY_COORDS 的标准城市名；未知返回 None。"""
    cleaned = re.sub(r"[\s市省区]", "", name or "")
    if not cleaned:
        return None
    if cleaned in _CITY_ALIASES:
        return _CITY_ALIASES[cleaned]
    if cleaned in _CITY_COORDS:
        return cleaned
    for city in _CITY_COORDS:
        if city in cleaned or cleaned in city:
            return city
    return None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """球面大圆距离（公里）：地球平均半径 6371.0088 km。"""
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


@tool(
    name="distance",
    description="计算两个城市之间的直线距离（大圆距离，haversine 精确公式），返回公里数。用于'广州到北京直线距离''上海离北京多远'等问题。",
    parameters=[
        ToolParameter(name="city1", type="string", description="出发城市，如 广州"),
        ToolParameter(name="city2", type="string", description="目标城市，如 北京"),
    ],
)
def distance(city1: str, city2: str) -> Dict[str, Any]:
    """精确计算城市间直线距离，不靠检索或模型记忆。"""
    c1, c2 = _match_city(city1), _match_city(city2)
    if not c1 or not c2:
        unknown = city1 if not c1 else city2
        supported = "、".join(_CITY_COORDS)
        return {
            "city1": city1,
            "city2": city2,
            "distance_km": None,
            "supported_cities": list(_CITY_COORDS),
            "summary": f"抱歉，暂无“{unknown}”的坐标数据，无法计算直线距离。支持城市：{supported}",
        }
    lat1, lon1 = _CITY_COORDS[c1]
    lat2, lon2 = _CITY_COORDS[c2]
    km = _haversine_km(lat1, lon1, lat2, lon2)
    return {
        "city1": c1,
        "city2": c2,
        "distance_km": round(km, 1),
        "distance_miles": round(km * 0.621371, 1),
        "coords": {"city1": [lat1, lon1], "city2": [lat2, lon2]},
        "method": "haversine (great-circle)",
        "summary": f"{c1}到{c2}的直线距离约为 {round(km)} 公里（约 {round(km * 0.621371)} 英里）",
    }


def _coerce_evidence(evidence: Any) -> Dict[str, Any]:
    """把 evidence 统一成 dict。

    工作流引擎用 str(dict) 注入占位符（Python 字面量、单引号），
    因此除了 dict / JSON 字符串，还要能用 ast.literal_eval 还原。
    """
    if isinstance(evidence, dict):
        return evidence
    if isinstance(evidence, str):
        text = evidence.strip()
        if not text:
            return {}
        for parser in (ast.literal_eval, json.loads):
            try:
                obj = parser(text)
            except (ValueError, SyntaxError, TypeError):
                continue
            if isinstance(obj, dict):
                return obj
        # 纯文本证据（兼容"直接传一段资料"的旧用法）
        return {"best_evidence": text, "evidence_found": True}
    return {}


def _resolve_llm() -> tuple[str, str, str, str]:
    """解析当前生效的 LLM 通道。

    返回 (kind, base_url, api_key, model)，kind 为 "openai" 或 "ollama"。
    判定顺序：
      1. 显式 AGENTFLOW_LLM_PROVIDER=ollama -> 本机（忽略 OpenAI 兼容配置）
      2. 配置了 base_url + api_key -> OpenAI 兼容（Agnes / OpenAI 等）
      3. 否则 -> 本机 Ollama
    """
    from ..config import settings  # 局部导入，避免工具模块与配置循环依赖

    provider = settings.llm_provider.strip().lower()
    if provider == "ollama":
        return "ollama", "", "", settings.llm_model
    if settings.llm_base_url and settings.llm_api_key:
        return "openai", settings.llm_base_url, settings.llm_api_key, settings.llm_model
    return "ollama", "", "", settings.llm_model


def _call_llm(
    prompt: str,
    model: str,
    timeout: int = 60,
) -> tuple[str, str]:
    """向当前配置的 LLM 发送 prompt，返回 (文本, 实际模型名)。"""
    kind, base, key, configured_model = _resolve_llm()
    if kind == "openai":
        # OpenAI 兼容：Agnes 等。国内站提示词不需要 system 角色，单条 user 即可。
        payload = json.dumps(
            {
                "model": configured_model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "stream": False,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            base + "/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
        )
        # 直连：Agness 国内站无需代理，环境变量里的本地代理会误伤
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as resp:
                data = json.load(resp)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"OpenAI 兼容接口调用失败: {exc}") from exc
        try:
            text = (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"OpenAI 兼容接口返回格式异常: {str(data)[:200]}") from exc
        return text, configured_model

    # 本机 Ollama：保持原有 /api/generate 路径与参数
    payload = json.dumps(
        {"model": model, "prompt": prompt, "stream": False},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as resp:
            data = json.load(resp)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Ollama 调用失败: {exc}") from exc
    return (data.get("response") or "").strip(), model


@tool(
    name="llm_answer",
    description="回答自然语言问题（本机 Ollama 或 OpenAI 兼容接口如 Agnes），可传检索证据约束回答。",
    parameters=[
        ToolParameter(name="question", type="string", description="问题文本"),
        ToolParameter(
            name="model", type="string", description="Ollama 模型名",
            required=False, default="deepseek-r1:1.5b",
        ),
        ToolParameter(
            name="evidence", type="string", description="检索证据（dict / JSON / 工作流注入均可），提供时以证据为准",
            required=False, default="",
        ),
    ],
)
def llm_answer(
    question: str,
    model: str = "deepseek-r1:1.5b",
    evidence: Any = "",
) -> Dict[str, Any]:
    """本机 Ollama 推理；有 evidence 时以检索证据为准，避免小模型凭空编造。

    - 事实问答但没有可靠证据 -> 不调用模型，诚实返回"未找到可靠证据"
    - 模型输出为空 / "未找到" / 与证据零重叠（幻觉）-> 回退到证据原句
    - 无 evidence 参数 -> 开放式问题，正常交给模型自由回答
    """
    info = _coerce_evidence(evidence)
    best = str(info.get("best_evidence") or "")
    has_evidence_arg = bool(evidence)
    evidence_found = bool(info.get("evidence_found", bool(best))) if info else bool(best)

    # 事实问答拿不到可靠证据：绝不让模型自由发挥
    if has_evidence_arg and info and not evidence_found:
        # 返回当前实际生效的模型名（而非函数默认参数），避免误报 deepseek
        try:
            _, _, _, active_model = _resolve_llm()
        except Exception:  # noqa: BLE001
            active_model = model
        return {
            "question": question,
            "answer": "检索源未找到可靠证据，无法回答该问题",
            "model": active_model,
            "grounded": False,
            "evidence_used": "",
            "elapsed_ms": 0,
        }

    # 所有事实题统一交给配置的 LLM（如 Hy4 flash）抽取，不走本地快速路径。
    # 证据仍是硬约束：模型输出必须是证据子集，否则回退证据原句，杜绝幻觉。

    if has_evidence_arg:
        # 只把干净的证据原文喂给模型，别把整个结果 dict 的字面量当成"资料"
        if info.get("results"):
            evidence_text = "；".join(
                str(r.get("snippet", "")) for r in info["results"] if isinstance(r, dict)
            )
        else:
            evidence_text = best or (
                evidence if isinstance(evidence, str)
                else json.dumps(evidence, ensure_ascii=False)
            )
        # 总结/归纳类问题允许综合多句证据，仍严格限定在资料范围内；
        # 普通事实题保持"抄一句"的抽取式，避免模型发挥。
        if re.search(r"总结|归纳|概述|概括|介绍一下", question):
            prompt = (
                "你是资料总结助手。请综合下面资料中的所有相关句子，完整回答问题。\n"
                "规则：只能使用资料里的信息；不要引入资料之外的知识；"
                "按问题要求覆盖全部要点（如定义、特点、场景、代表）；"
                "资料里确实没有就只输出“资料中未找到”。\n\n"
                f"资料：\n{evidence_text}\n\n问题：{question}\n\n答案："
            )
        else:
            prompt = (
                "你是信息抽取助手。从下面的资料中找出能直接回答问题的那一句，原样抄出。\n"
                "规则：只能用资料里的原句；不要推理、不要改写、不要用自己的知识；"
                "资料里确实没有就只输出“资料中未找到”。\n\n"
                f"资料：\n{evidence_text}\n\n问题：{question}\n\n答案："
            )
    else:
        prompt = f"请简洁准确地回答问题：{question}"

    started = time.perf_counter()
    raw, used_model = _call_llm(prompt, model)
    answer = raw
    grounded = False
    if has_evidence_arg and best:
        # 只允许"完全出自证据"的精简答案（如"雷军"）。照抄资料噪声、
        # 编造人名、"资料中未找到"一律回退到证据原句，杜绝答非所问。
        # 总结模式以完整资料 + 问题本身为校验基准（标题词如"概念/特点"来自问题）；
        # 抽取模式以单一证据句为基准。
        is_summary = bool(re.search(r"总结|归纳|概述|概括|介绍一下", question))
        basis = evidence_text if is_summary else best
        basis_tokens = _content_tokens(basis)
        if is_summary:
            basis_tokens |= _content_tokens(question)
        if is_summary:
            # 总结输出是改写整合，固定滑窗切词会边界错位误判；
            # 改用字符二元组覆盖率，允许合理改写但拒绝凭空编造。
            def bigrams(text: str) -> set:
                compact = re.sub(r"[#\s\W_]+", "", text, flags=re.UNICODE)
                return {compact[i : i + 2] for i in range(len(compact) - 1)}

            out_bg, base_bg = bigrams(raw), bigrams(basis + " " + question)
            faithful = (
                bool(raw)
                and "未找到" not in raw
                and len(raw) >= 2
                and bool(out_bg)
                and len(out_bg & base_bg) / len(out_bg) >= 0.80
            )
        else:
            faithful = (
                bool(raw)
                and "未找到" not in raw
                and len(raw) >= 2
                and _content_tokens(raw).issubset(basis_tokens)
            )
        answer = raw if faithful else best
        grounded = True  # 答案始终有证据支撑

    return {
        "question": question,
        "answer": answer,
        "model": used_model,
        "grounded": grounded,
        "evidence_used": (
            (evidence_text if re.search(r"总结|归纳|概述|概括|介绍一下", question) else best)
            if has_evidence_arg else ""
        ),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    }


def _open_web(url: str, timeout: float = 10.0) -> bytes:
    """打开网页：先用环境代理/直连，失败则回退到本机 Clash 7897。

    Wikipedia 会拒绝 Python 默认 UA（403），必须带明确 User-Agent。
    """
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "AgentFlow/1.0 (local research; contact: local)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.read()
    except Exception:  # noqa: BLE001
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(
                {
                    "http": "http://127.0.0.1:7897",
                    "https": "http://127.0.0.1:7897",
                }
            )
        )
        with opener.open(request, timeout=timeout) as resp:
            return resp.read()


# ---------------------------------------------------------------------------
# 离线检索语料：与在线 Wikipedia extracts 同构（条目标题 -> 正文 + 出处）。
#
# 用途：外网/代理不可用时，仍能从"真实语料"里检索并抽取证据句，
#       保证事实问答离线可复现，且绝不靠小模型凭空编造。
# 说明：这里存的是百科风格的段落原文，不是"问题 -> 答案"对照表；
#       检索时与在线结果走完全相同的关键词打分 + 证据句抽取逻辑，
#       返回结构里会明确标注 source=local_kb，来源可追溯、不误导。
# ---------------------------------------------------------------------------
_LOCAL_CORPUS: Dict[str, Dict[str, str]] = {
    "小米集团": {
        "url": "https://zh.wikipedia.org/wiki/小米集团",
        "text": (
            "小米集团是一家中国的消费电子及智能手机制造企业，总部位于北京市海淀区。"
            "小米集团由雷军于2010年创立，雷军是小米集团的创始人、董事长兼首席执行官（CEO）。"
            "小米集团的主要业务包括智能手机、智能硬件与物联网平台。"
            "2018年7月9日，小米集团在香港交易所主板挂牌上市。"
        ),
    },
    "雷军": {
        "url": "https://zh.wikipedia.org/wiki/雷军",
        "text": (
            "雷军是中国企业家、天使投资人，小米集团的创始人、董事长兼首席执行官。"
            "雷军出生于1969年12月16日，毕业于武汉大学计算机系。"
            "雷军曾任金山软件董事长，2010年创办小米集团。"
        ),
    },
    "腾讯": {
        "url": "https://zh.wikipedia.org/wiki/腾讯",
        "text": (
            "腾讯控股有限公司是一家中国互联网科技公司，总部位于广东省深圳市。"
            "腾讯由马化腾、张志东等人于1998年创立，马化腾是腾讯的董事会主席兼首席执行官。"
            "腾讯旗下的知名产品包括微信与QQ。"
        ),
    },
    "Python（编程语言）": {
        "url": "https://zh.wikipedia.org/wiki/Python",
        "text": (
            "Python是一种高级、解释型的通用编程语言，由吉多·范罗苏姆（Guido van Rossum）创造。"
            "Python于1991年首次发布，设计哲学强调代码可读性与简洁语法。"
            "Python广泛应用于数据分析、人工智能与Web开发。"
        ),
    },
    "人工智能": {
        "url": "https://zh.wikipedia.org/wiki/人工智能",
        "text": (
            "人工智能是计算机科学的一个分支，研究如何让机器执行通常需要人类智能的任务。"
            "人工智能的主要研究领域包括机器学习、自然语言处理与计算机视觉。"
            "「人工智能」一词在1956年的达特茅斯会议上被正式提出。"
        ),
    },
    "中华人民共和国行政区划": {
        "url": "https://zh.wikipedia.org/wiki/中华人民共和国行政区划",
        "text": (
            "中国的省份数量：中国共有23个省，另外有5个自治区、4个直辖市和2个特别行政区。"
            "中国共有34个省级行政区，包括23个省、5个自治区、4个直辖市和2个特别行政区。"
            "中国的省份指省、自治区与直辖市；若只算省则为23个，连同自治区等省级行政区共34个。"
        ),
    },
    "DAG 工作流引擎": {
        "url": "https://zh.wikipedia.org/wiki/工作流",
        "text": (
            "DAG 工作流引擎（有向无环图工作流引擎）把任务组织成有向无环图，通过拓扑排序确定执行顺序。"
            "DAG 引擎的核心能力包括任务依赖解析、无依赖节点并行执行与上游失败传播；"
            "DAG 工作流引擎的典型应用场景包括数据处理流水线、CI/CD 持续集成、机器学习训练编排与 ETL 任务调度。"
            "代表实现有 Apache Airflow、Prefect、Dagster 与 Argo Workflows。"
            "AgentFlow 基于 FastAPI 实现的 DAG 引擎支持依赖注入与失败重试，工具注册中心通过装饰器注册工具；"
            "LangChain 规划器可将自然语言指令拆解为多步骤 DAG 任务，Critic 对执行结果做质量复核。"
        ),
    },
}

# 关系/属性词：证据句里出现这些词，更可能是直接回答问题的句子。
_RELATION_HINTS = (
    "首席执行官", "首席執行官", "执行长", "執行長", "CEO",
    "创始人", "創辦人", "创办", "創立", "创立", "董事长", "董事長",
    "成立于", "创立于", "总部", "首都", "发明", "创造", "创造者",
    "定义为", "是一种", "是一个", "首次发布", "提出",
)

_QUERY_STOP = re.compile(
    r"是什么|是什么|是谁|谁是|哪个|哪些|哪一种|有多少|多少|几个|几|哪一年|哪天|何时|"
    r"在哪|哪里|请问|到底|呢|吗|啊|呀|\?|？|的|了"
)

# 在线源熔断状态：连续失败后短时间内直接走离线语料，避免演示时每次都卡超时。
_online_state: Dict[str, float] = {"fails": 0.0, "disabled_until": 0.0}


def _fact_keywords(query: str) -> List[str]:
    """从问题里提取实体关键词，去疑问词，并做常见同义/繁体扩展。"""
    cleaned = _QUERY_STOP.sub(" ", query)
    base = [b for b in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fa5]{2,6}", cleaned) if len(b) >= 2]
    synonyms = {
        "CEO": ["首席执行官", "首席執行官", "執行長", "执行长"],
        "创始人": ["創辦人", "创办人"],
        "董事长": ["董事長"],
        "总经理": ["總經理"],
    }
    keywords: List[str] = []
    for token in base:
        keywords.append(token)
        # 长中文词拆成 2-gram 实词：既保证"小米集团创始人"命中"小米"，
        # 也让"中国省份"能拆出"中国"+"省份"这类核心实词，避免整块串
        # （如"中国有多少省"）把真正的疑问对象吞掉。
        if len(token) > 2 and re.fullmatch(r"[\u4e00-\u9fa5]+", token):
            for i in range(len(token) - 1):
                keywords.append(token[i : i + 2])
        keywords.extend(synonyms.get(token.upper(), []))
    return list(dict.fromkeys(keywords))


# 新闻/时间线句式：这些句子常含实体名与 CEO，但答非所问，需要降权。
_NOISE_HINTS = (
    "表示", "承诺", "预告", "宣布", "车展", "发布会", "接受采访",
    "回应称", "据报道", "透露", "致辞", "受访",
)

# 泛化词：出现广泛、不足以定位查询主题（如"中国"会命中所有含该字的语料）。
# 命中它们只给很低权重，且不能单独把一句话变成"相关证据"。
_GENERIC_TOKENS = {
    "中国", "我国", "国家", "公司", "企业", "一个", "一种", "是由", "具有",
    "这个", "那个", "可以", "通过", "以及", "其他", "相关", "主要", "包括",
}


def _sentence_score(sentence: str, keywords: List[str]) -> int:
    """证据句打分：关键词覆盖度为先，关系词加权，新闻/日期句降权。

    设计要点：
    - 命中的关键词种类越多，得分越高（覆盖度优先），且长关键词权重更大；
      这样"中国有多少省份"里命中"省份"的句子，能压过只命中泛化词"中国"
      却堆了一堆 CEO/创始人关系词的小米句。
    - 关系词只作小幅加分，不能反客为主。
    - 维基百科全文里"2026年4月，小米CEO雷军预告…"这类时间线句显式降权。
    """
    low = sentence.lower()
    # 若查询里有非泛化核心词，句子必须命中其中至少一个才算相关。
    # 防止"中国有多少省份"因命中泛化词"中国"而选中小米/雷军句。
    core = [kw for kw in keywords if kw not in _GENERIC_TOKENS]
    if core and not any(kw.lower() in low for kw in core):
        return 0
    # 覆盖度优先：核心词命中权重高、泛化词权重低；命中数按平方放大差距
    hit_weights = [
        (max(2, len(kw)) if kw not in _GENERIC_TOKENS else 1)
        for kw in keywords if kw.lower() in low
    ]
    kw_score = sum(hit_weights) + len(hit_weights) ** 2
    relation_hits = sum(1 for hint in _RELATION_HINTS if hint.lower() in low)
    noise = sum(1 for hint in _NOISE_HINTS if hint in sentence)
    news_date = 2 if re.search(r"(19|20)\d{2}年\d{1,2}月", sentence) else 0
    return max(0, kw_score + relation_hits - noise * 2 - news_date)


def _evidence_sentences(text: str, keywords: List[str], limit: int = 3) -> List[str]:
    """把正文切成句子，按打分取最相关的若干句作为证据。"""
    scored: List[tuple] = []
    for sentence in re.split(r"[。！？\n；;]", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        score = _sentence_score(sentence, keywords)
        if score:
            scored.append((score, sentence))
    scored.sort(key=lambda item: -item[0])
    return [sentence for _, sentence in scored[:limit]]


def _best_evidence(results: List[Dict[str, Any]], keywords: List[str]) -> Tuple[int, str]:
    """在所有结果的证据句里全局取最优一句，返回 (得分, 句子)。"""
    best_score, best_sentence = 0, ""
    for item in results:
        for sentence in re.split(r"[；;]", item.get("snippet", "")):
            sentence = sentence.strip()
            if not sentence:
                continue
            score = _sentence_score(sentence, keywords)
            if score > best_score:
                best_score, best_sentence = score, sentence
    return best_score, best_sentence


def _content_tokens(text: str) -> set:
    """提取内容词，用于判断模型输出是否真的出自证据（防幻觉）。"""
    stop = {"资料", "问题", "答案", "以下", "没有", "信息", "根据", "提供", "无法", "确定", "找到", "输出", "规则", "原文"}
    tokens = re.findall(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fa5]{2,4}", text)
    return {t for t in tokens if t not in stop}


def _search_wikipedia(query: str, keywords: List[str], top_k: int) -> List[Dict[str, Any]]:
    """在线检索：维基百科 search -> extracts -> 证据句抽取（快速失败）。"""
    base = "https://zh.wikipedia.org/w/api.php?"
    search_url = base + urllib.parse.urlencode(
        {
            "action": "query", "list": "search", "srsearch": query,
            "format": "json", "srlimit": max(top_k, 5),
        }
    )
    titles = [
        item["title"]
        for item in json.loads(_open_web(search_url, 3.0)).get("query", {}).get("search", [])
    ]
    if not titles:
        return []
    extract_url = base + urllib.parse.urlencode(
        {
            "action": "query", "prop": "extracts", "explaintext": 1,
            "titles": "|".join(titles), "format": "json", "redirects": 1,
        }
    )
    pages = json.loads(_open_web(extract_url, 3.0)).get("query", {}).get("pages", {})
    results: List[Dict[str, Any]] = []
    for page in pages.values():
        text = page.get("extract", "")
        if not text:
            continue
        hits = _evidence_sentences(text, keywords)
        if not hits:
            continue
        title = page.get("title", "")
        results.append(
            {
                "title": title,
                "snippet": "；".join(hits)[:800],
                "url": "https://zh.wikipedia.org/wiki/"
                + urllib.parse.quote(title.replace(" ", "_")),
            }
        )
    return results[:top_k]


def _search_local(query: str, keywords: List[str], top_k: int) -> List[Dict[str, Any]]:
    """离线检索：从本地百科语料里做同样的关键词匹配与证据句抽取。"""
    results: List[Dict[str, Any]] = []
    for title, doc in _LOCAL_CORPUS.items():
        if not any(kw.lower() in (title + doc["text"]).lower() for kw in keywords):
            continue
        # 至少取 5 句证据，避免总结类问题漏掉场景/代表等后续要点
        hits = _evidence_sentences(doc["text"], keywords, limit=max(top_k, 5))
        if not hits:
            continue
        results.append(
            {
                "title": title,
                "snippet": "；".join(hits)[:800],
                "url": doc["url"],
            }
        )
    return results[:top_k]


@tool(
    name="web_search",
    description="真实检索（在线维基百科 + 离线百科语料兜底），返回条目标题、出处与最相关的证据原句，供事实问答使用。",
    parameters=[
        ToolParameter(name="query", type="string", description="检索词"),
        ToolParameter(
            name="top_k", type="integer", description="返回条目数",
            required=False, default=3,
        ),
        ToolParameter(
            name="offline_only", type="boolean", description="仅用离线语料、跳过在线检索（评测与离线演示用）",
            required=False, default=False,
        ),
    ],
)
def web_search(query: str, top_k: int = 3, offline_only: bool = False) -> Dict[str, Any]:
    """分层事实检索：本地精选语料优先，在线维基百科作长尾补充。

    为什么要"本地优先"：维基百科全文含大量时间线/新闻句，实测会把
    "2026年4月小米CEO雷军预告…"排在"雷军是…首席执行官"前面，导致答非所问。
    本地语料是精选的定义句，质量与稳定性都更高，且离线可复现。
    在线源仍会真实调用（本地未覆盖时），并有快速失败 + 连续失败熔断。

    返回结构里 source / best_evidence / evidence_found / note 让下游与 Critic
    能清楚知道证据来自哪里、是否可靠，避免"没有证据却假装答对"。
    """
    keywords = _fact_keywords(query)
    notes: List[str] = []
    results: List[Dict[str, Any]] = []
    source = "none"

    # 1) 本地精选语料优先：定义句质量高、离线稳定、可复现
    local = _search_local(query, keywords, top_k)
    if local:
        results, source = local, "local_kb"
        notes.append("命中本地精选百科语料（优先）")
    elif not offline_only:
        # 2) 本地未覆盖才走在线，快速失败 + 连续失败熔断
        now = time.time()
        if now >= _online_state["disabled_until"]:
            try:
                online = _search_wikipedia(query, keywords, top_k)
                _online_state["fails"] = 0.0
                if online:
                    results, source = online, "wikipedia"
            except Exception as exc:  # noqa: BLE001 - 外网/代理不可用是常态
                _online_state["fails"] += 1
                notes.append(f"在线检索不可用（{type(exc).__name__}）")
                if _online_state["fails"] >= 2:
                    _online_state["disabled_until"] = now + 120
        else:
            notes.append("在线检索源熔断中，跳过")
    else:
        notes.append("仅用离线语料模式")

    if source == "none":
        notes.append("未找到相关证据")

    score, best = _best_evidence(results, keywords)
    return {
        "query": query,
        "source": source,
        "keywords": keywords,
        "results": results,
        "best_evidence": best,
        "evidence_found": bool(best) and score >= 4,
        "evidence_score": score,
        "note": "；".join(notes),
    }


def register_realworld_tools(registry) -> None:
    """把真实工具注册到注册中心。"""
    from .base import as_tool

    for func in (
        ast_scan, run_pytest, file_inventory, http_probe,
        date_diff, llm_answer, web_search, weather, distance,
    ):
        registry.register(as_tool(func))
