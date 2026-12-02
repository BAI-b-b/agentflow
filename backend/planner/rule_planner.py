"""规则规划器（零依赖、离线可跑）。

通过意图识别将自然语言指令拆解为 DAG。设计目的：
    1. 无 API Key 环境下也能完整演示平台链路；
    2. 作为 LangChainPlanner 的降级兜底（fallback）；
    3. 展示"自然语言 -> 复杂自动化任务"的转换思路。

算术意图额外支持中文数字与口语化运算表达（如"三点五乘以二"），
在没有 LLM 的情况下也能理解常见的自然语言算式。
另支持日期倒计时意图（如"距离2027年还有多久"），交给 date_diff 真实计算；
城市直线距离（如"广州到北京直线距离"）交给 distance 用 haversine 精确计算。
"""

from __future__ import annotations

import re
import urllib.request
import uuid
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from ..models import TaskNode, Workflow
from ..tools.base import ToolRegistry


# 中文数字 -> 阿拉伯数字映射
_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

# 口语化运算符 -> 符号（按长度降序，避免"乘以"被"乘"截断）
_OP_WORDS = [
    ("乘以", "*"), ("乘", "*"), ("×", "*"),
    ("加上", "+"), ("加", "+"),
    ("减去", "-"), ("减", "-"),
    ("除以", "/"), ("除", "/"), ("÷", "/"),
]

# 常见城市（天气/距离意图共用，避免与 realworld 循环导入重复维护）
_KNOWN_CITIES = (
    "广州", "北京", "上海", "深圳", "杭州", "成都", "武汉",
    "西安", "南京", "重庆", "长沙", "香港",
)


class RulePlanner:
    """基于关键词模板的任务规划器。"""

    def __init__(
        self,
        registry: ToolRegistry,
        use_real_llm_fallback: Optional[bool] = None,
    ) -> None:
        """
        use_real_llm_fallback:
            None  = 自动探测本机 Ollama，可用则用真实模型兜底
            True  = 强制真实模型兜底
            False = 强制 mock 兜底（离线可复现，测试用）
        """
        self.registry = registry
        self._use_real_llm_fallback = use_real_llm_fallback

    @staticmethod
    @lru_cache(maxsize=1)
    def _ollama_available() -> bool:
        """判断真实 LLM 是否可用：Agnes/OpenAI 兼容配置优先，否则探测本机 Ollama。

        结果进程内缓存，避免每次规划都探测（方法名保留以兼容旧调用/测试）。
        """
        from ..config import settings

        if (
            settings.llm_provider.strip().lower() != "ollama"
            and settings.llm_base_url
            and settings.llm_api_key
        ):
            return True
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open("http://127.0.0.1:11434/api/tags", timeout=1) as resp:
                return resp.status == 200
        except Exception:
            return False

    def plan(
        self, instruction: str, context: Optional[Dict[str, Any]] = None
    ) -> Workflow:
        """将指令解析为工作流。"""
        context = context or {}
        nodes: List[TaskNode] = []
        text = instruction.strip()

        # 意图 1：算术计算（基于能否提取出合法表达式，不依赖固定触发词）
        expression = self._extract_expression(text)
        if expression:
            nodes.append(
                TaskNode(
                    id="t_calc",
                    tool="calculator",
                    params={"expression": expression},
                )
            )

        # 意图 2：文本统计
        if re.search(r"统计|字数|词数|行数|stats", text, re.I):
            target = context.get("text") or self._extract_quoted(text) or text
            nodes.append(
                TaskNode(id="t_stats", tool="text_stats", params={"text": target})
            )

        # 意图 3：检索 + 总结（构建有依赖的 DAG）
        # 有真实 LLM 时用 web_search + llm_answer（Hy4 flash 等）；
        # 无 LLM 时才退回 mock_search + mock_llm 离线演示。
        available_tools = {tool.name for tool in self.registry.list_tools()}
        use_real = self._use_real_llm_fallback
        if use_real is None:
            use_real = self._ollama_available()
        real_qa = use_real and {"web_search", "llm_answer"}.issubset(available_tools)

        if re.search(r"搜索|检索|查找|search|总结|归纳", text, re.I):
            query = self._extract_quoted(text) or re.sub(
                r"搜索|检索|查找|总结一下|归纳一下|请|帮我|的", " ", text
            ).strip() or text
            if real_qa:
                nodes.append(
                    TaskNode(
                        id="t_search",
                        tool="web_search",
                        params={"query": query, "top_k": 3},
                    )
                )
                nodes.append(
                    TaskNode(
                        id="t_summary",
                        tool="llm_answer",
                        params={
                            "question": f"请基于检索结果总结：{text}",
                            "evidence": "{{t_search.output}}",
                        },
                        depends_on=["t_search"],
                    )
                )
            else:
                nodes.append(
                    TaskNode(
                        id="t_search",
                        tool="mock_search",
                        params={"query": query, "top_k": 3},
                    )
                )
                nodes.append(
                    TaskNode(
                        id="t_summary",
                        tool="mock_llm",
                        params={
                            "prompt": "请总结以下检索结果：{{t_search.output}}",
                            "max_tokens": 200,
                        },
                        depends_on=["t_search"],
                    )
                )

        # 意图 4：日期倒计时（距离某日期还有多久）
        if re.search(r"距离|还有多久|还有多少天|还有几天|倒计时", text) and re.search(
            r"\d{4}\s*年|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}\s*月", text
        ):
            nodes.append(
                TaskNode(
                    id="t_date",
                    tool="date_diff",
                    params={"target": self._extract_date_target(text)},
                )
            )

        # 意图 5：天气查询（专用工具，避免规划器拿 http_probe 抓原始响应头）
        available = {tool.name for tool in self.registry.list_tools()}
        if "weather" in available and re.search(r"天气|气温|天气预报|下雨|温度", text):
            # 城市名：优先从已知常见城市反查，避免正则把"近/未来/天气"吃进去
            city = next((c for c in _KNOWN_CITIES if c in text), None)
            if not city:
                cleaned = re.sub(
                    r"天气预报|天气|气温|温度|未来|这周|近几天|这几天|近|几|多少|"
                    r"\d+\s*天|市|的|查询|问一下|告诉我|下雨",
                    " ", text,
                )
                match = re.search(r"([\u4e00-\u9fa5]{2,4})", cleaned)
                city = match.group(1) if match else (context.get("city") or "广州")
            days_match = re.search(r"(\d+)\s*天", text)
            days = min(int(days_match.group(1)), 5) if days_match else 5
            nodes.append(
                TaskNode(id="t_weather", tool="weather", params={"city": city, "days": days})
            )

        # 意图 6：事实问答（真实检索 → 基于证据回答，避免小模型凭空编造）
        if (
            re.search(r"是谁|是什么|谁是|哪个|哪一年|何时|在哪", text)
            and not any(node.tool == "mock_search" for node in nodes)
            and {"web_search", "llm_answer"}.issubset(available)
        ):
            # 去掉疑问词再检索，避免"小米CEO是谁"这种整句拉低检索命中率
            query = self._extract_quoted(text) or " ".join(
                re.sub(
                    r"是谁|是什么|谁是|哪个|哪一年|何时|在哪|请问|到底|呢|吗|\?|？",
                    " ", text,
                ).split()
            )
            nodes.append(
                TaskNode(
                    id="t_search",
                    tool="web_search",
                    params={"query": query, "top_k": 3},
                )
            )
            nodes.append(
                TaskNode(
                    id="t_answer",
                    tool="llm_answer",
                    params={"question": text, "evidence": "{{t_search.output}}"},
                    depends_on=["t_search"],
                )
            )

        # 意图 7：城市直线距离（精确计算，不用检索或模型估算）
        if "distance" in available and re.search(
            r"直线距离|相距|距离.{0,12}(多远|多少公里|多少千米|公里|千米|km)"
            r"|离.{0,12}(多远|多少公里|多少千米|公里|千米|km)",
            text,
            re.I,
        ):
            cities = [c for c in _KNOWN_CITIES if c in text]
            if len(cities) >= 2:
                nodes.append(
                    TaskNode(
                        id="t_distance",
                        tool="distance",
                        params={"city1": cities[0], "city2": cities[1]},
                    )
                )

        # 兜底：真实 LLM（Hy4 flash / Agnes / Ollama）可用则直接回答，否则退回 mock
        if not nodes:
            if use_real and "llm_answer" in available_tools:
                nodes.append(
                    TaskNode(
                        id="t_answer",
                        tool="llm_answer",
                        params={"question": text},
                    )
                )
            else:
                nodes.append(
                    TaskNode(
                        id="t_llm",
                        tool="mock_llm",
                        params={"prompt": text, "max_tokens": 256},
                    )
                )

        return Workflow(
            id=f"wf_{uuid.uuid4().hex[:8]}",
            name="自动规划工作流",
            description=instruction,
            nodes=nodes,
        )

    @staticmethod
    def _extract_date_target(text: str) -> str:
        """从倒计时指令里提取目标日期文本。"""
        patterns = [
            r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日?",
            r"\d{4}[-/]\d{1,2}[-/]\d{1,2}",
            r"\d{4}\s*年",
            r"\d{1,2}\s*月\s*\d{1,2}\s*日?",
        ]
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(0).strip()
        return text

    @staticmethod
    def _extract_quoted(text: str) -> Optional[str]:
        """提取引号内的内容（支持中英文引号）。"""
        match = re.search(r"[\"“'‘]([^\"”'’]+)[\"”'’]", text)
        return match.group(1).strip() if match else None

    @staticmethod
    def _cn_int_to_int(token: str) -> int:
        """把中文整数（含十/百/千）转成 int，如 二十三 -> 23。"""
        if not token:
            return 0
        total = 0
        current = 0
        for ch in token:
            if ch in _CN_DIGITS:
                current = _CN_DIGITS[ch]
            elif ch == "十":
                total += (current or 1) * 10
                current = 0
            elif ch == "百":
                total += (current or 1) * 100
                current = 0
            elif ch == "千":
                total += (current or 1) * 1000
                current = 0
        return total + current

    @classmethod
    def _cn_number_to_str(cls, token: str) -> str:
        """把中文数字（可带'点'小数）转成数字字符串，如 三点五 -> 3.5。"""
        if "点" in token:
            int_part, _, dec_part = token.partition("点")
            integer = cls._cn_int_to_int(int_part) if int_part else 0
            decimals = "".join(
                str(_CN_DIGITS[ch]) for ch in dec_part if ch in _CN_DIGITS
            )
            return f"{integer}.{decimals}" if decimals else str(integer)
        return str(cls._cn_int_to_int(token))

    @classmethod
    def _extract_expression(cls, text: str) -> Optional[str]:
        """从自然语言提取算术表达式，支持中文数字与口语化运算符。"""
        cleaned = re.sub(
            r"计算|帮我算|算一下|算算|等于多少|是多少|的结果|evaluate|calculate",
            "",
            text,
            flags=re.I,
        )
        # 去掉"一下""下"等残留在数字前的量词，避免 十三.五 这类误解析
        cleaned = re.sub(r"^一下|^下", "", cleaned)
        cleaned = cleaned.strip(" 。.,，？?")

        # 口语化运算符 -> 符号
        for word, symbol in _OP_WORDS:
            cleaned = cleaned.replace(word, symbol)

        # 中文数字 -> 阿拉伯数字（匹配连续中文数字/点）
        def _replace_cn(match: "re.Match[str]") -> str:
            return cls._cn_number_to_str(match.group(0))

        cleaned = re.sub(r"[零〇一二两三四五六七八九十百千万点]+", _replace_cn, cleaned)

        # 仅保留数字与运算符；去掉纯数字无运算符的情况（避免把"统计第五行"当算式）
        expr = "".join(
            ch for ch in cleaned if ch.isdigit() or ch in "+-*/()%^ ."
        ).strip()
        if not expr or not re.search(r"[+\-*/%^]", expr):
            return None
        return expr
