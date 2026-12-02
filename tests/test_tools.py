"""工具系统单元测试。"""

import pytest

from backend.tools.base import ToolRegistry, as_tool
from backend.tools.builtin import (
    calculator,
    json_extract,
    mock_search,
    register_builtin_tools,
    text_stats,
)


@pytest.fixture()
def registry() -> ToolRegistry:
    return register_builtin_tools(ToolRegistry())


def test_calculator_security():
    """安全计算器：拒绝非法语法。"""
    assert as_tool(calculator).callable("2 + 3 * 4")["value"] == 14
    with pytest.raises(ValueError):
        as_tool(calculator).callable("__import__('os')")


def test_text_stats():
    result = as_tool(text_stats).callable("hello world")
    assert result == {"chars": 11, "words": 2, "lines": 1}


def test_json_extract():
    result = as_tool(json_extract).callable({"a": {"b": 7}}, "a.b")
    assert result["value"] == 7
    with pytest.raises(KeyError):
        as_tool(json_extract).callable({}, "a.b")


def test_registry_schemas(registry):
    tools = registry.list_tools()
    assert len(tools) == 5
    schemas = registry.list_schemas()
    assert any(s["name"] == "calculator" for s in schemas)
    calc_schema = next(s for s in schemas if s["name"] == "calculator")
    assert calc_schema["parameters"]["required"] == ["expression"]


@pytest.mark.asyncio
async def test_tool_async_run(registry):
    tool = registry.get("calculator")
    result = await tool.run(expression="(1+2)**3")
    assert result["value"] == 27


def test_http_probe_max_bytes_validation():
    """http_probe 的 max_bytes 参数可配置，拒绝负数。"""
    from backend.tools.realworld import http_probe

    with pytest.raises(ValueError):
        as_tool(http_probe).callable("http://example.com", max_bytes=-1)
    # schema 中应包含 max_bytes 参数
    params = {p.name for p in as_tool(http_probe).parameters}
    assert "max_bytes" in params


def test_date_diff_tool():
    """date_diff 真实计算日期差，不是回显指令。"""
    from backend.tools.realworld import date_diff

    out = as_tool(date_diff).callable("2027年")
    assert out["target"] == "2027-01-01"
    assert isinstance(out["days"], int)
    assert "距离" in out["description"] or "已过去" in out["description"]

    out2 = as_tool(date_diff).callable("2030-01-01")
    assert out2["target"] == "2030-01-01"
    with pytest.raises(ValueError):
        as_tool(date_diff).callable("不知道什么时候")


def test_web_search_local_kb():
    """离线语料确定性命中：证据句能直接回答问题，不依赖外网。"""
    from backend.tools.realworld import web_search

    out = as_tool(web_search).callable("小米CEO", offline_only=True)
    assert out["source"] == "local_kb"
    assert out["evidence_found"] is True
    assert "雷军" in out["best_evidence"]
    assert "首席执行官" in out["best_evidence"]
    assert out["results"][0]["url"].startswith("https://")


def test_web_search_no_evidence():
    """没有证据时明确标记，不假装答对。"""
    from backend.tools.realworld import web_search

    out = as_tool(web_search).callable("不存在的东西xyz是谁", offline_only=True)
    assert out["source"] == "none"
    assert out["evidence_found"] is False
    assert out["best_evidence"] == ""


def test_web_search_quantity_query_not_hijacked_by_generic_token():
    """数量问句不能被泛化词"中国"劫持到小米CEO句（真实 bug 回归）。

    "中国有多少省份"必须提取出核心词"省份"，命中行政区划语料，
    且证据句包含具体数量，而不是关系词堆砌的 CEO 定义句。
    """
    from backend.tools.realworld import web_search, _fact_keywords

    kws = _fact_keywords("中国有多少省份")
    assert "省份" in kws

    out = as_tool(web_search).callable("中国有多少省份", offline_only=True)
    assert out["source"] == "local_kb"
    assert out["evidence_found"] is True
    assert "省份" in out["best_evidence"]
    assert "小米" not in out["best_evidence"]
    assert "雷军" not in out["best_evidence"]
    assert "23个省" in out["best_evidence"] or "34个省级行政区" in out["best_evidence"]


def test_llm_answer_always_calls_model(monkeypatch):
    """全切模型模式：即使高置信度本地证据也必须调用配置的大模型。"""
    from backend.tools import realworld

    called = {"n": 0}

    def fake_call(prompt, model, timeout=60):
        called["n"] += 1
        # 模型返回证据的子集，应被采纳
        return "中国共有23个省", "hy4-flash"

    monkeypatch.setattr(realworld, "_call_llm", fake_call)
    evidence = {
        "source": "local_kb",
        "evidence_found": True,
        "evidence_score": 14,
        "best_evidence": "中国共有23个省、5个自治区、4个直辖市和2个特别行政区",
    }
    out = as_tool(realworld.llm_answer).callable("中国有多少省份", evidence=evidence)
    assert called["n"] == 1, "高置信度证据也必须调用模型"
    assert out["grounded"] is True
    assert out["model"] == "hy4-flash"
    assert "23个省" in out["answer"]


def test_evidence_sentences_downweight_news():
    """新闻/时间线句降权后，定义句才能排到最前。"""
    from backend.tools.realworld import _evidence_sentences, _fact_keywords

    keywords = _fact_keywords("小米CEO是谁")
    text = (
        "2026年4月，小米CEO雷军在当年北京车展上预告了小米YU7 GT的一些信息。"
        "雷军是小米集团的创始人、董事长兼首席执行官（CEO）。"
    )
    hits = _evidence_sentences(text, keywords)
    assert hits
    assert "首席执行官" in hits[0]
    assert "YU7" not in hits[0]


def test_coerce_evidence_literal():
    """工作流用 str(dict) 注入证据，必须能还原成 dict；纯文本也兼容。"""
    from backend.tools.realworld import _coerce_evidence

    ev = {"source": "local_kb", "best_evidence": "雷军是小米CEO", "evidence_found": True}
    back = _coerce_evidence(str(ev))
    assert back["source"] == "local_kb"
    assert back["evidence_found"] is True
    assert _coerce_evidence("雷军是小米CEO")["best_evidence"] == "雷军是小米CEO"


def test_llm_answer_no_evidence():
    """没有可靠证据时不调用模型，诚实拒绝，grounded=False。"""
    from backend.tools.realworld import llm_answer

    out = as_tool(llm_answer).callable(
        "某冷门问题", evidence={"evidence_found": False, "best_evidence": ""}
    )
    assert "未找到可靠证据" in out["answer"]
    assert out["grounded"] is False
    assert out["elapsed_ms"] == 0


def test_llm_channel_openai_compatible(monkeypatch):
    """配置 Agnes 等 OpenAI 兼容接口时走 /chat/completions，Bearer 认证与模型名正确。"""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from backend import config
    from backend.tools import realworld

    captured: dict = {}

    class FakeLLM(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            captured["path"] = self.path
            captured["auth"] = self.headers.get("Authorization")
            captured["body"] = json.loads(self.rfile.read(size))
            out = json.dumps(
                {"choices": [{"message": {"content": "FAKE_AGNES_REPLY"}}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), FakeLLM)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    try:
        fake_settings = config.Settings(
            llm_provider="agnes",
            llm_base_url=f"http://127.0.0.1:{port}/v1",
            llm_api_key="fake-key",
            llm_model="agnes-3.0-flash",
        )
        monkeypatch.setattr(config, "settings", fake_settings)

        kind, base, key, model = realworld._resolve_llm()
        assert (kind, base, key, model) == (
            "openai", f"http://127.0.0.1:{port}/v1", "fake-key", "agnes-3.0-flash"
        )

        out = realworld.llm_answer("你好")
        assert out["answer"] == "FAKE_AGNES_REPLY"
        assert out["model"] == "agnes-3.0-flash"
        assert captured["path"] == "/v1/chat/completions"
        assert captured["auth"] == "Bearer fake-key"
        assert captured["body"]["model"] == "agnes-3.0-flash"
        assert captured["body"]["messages"][0]["role"] == "user"
    finally:
        server.shutdown()


def test_llm_channel_ollama_when_explicit(monkeypatch):
    """显式 provider=ollama 时忽略 OpenAI 兼容配置，保持本机通道。"""
    from backend import config
    from backend.tools import realworld

    fake_settings = config.Settings(
        llm_provider="ollama",
        llm_base_url="https://example.invalid/v1",
        llm_api_key="should-be-ignored",
        llm_model="deepseek-r1:1.5b",
    )
    monkeypatch.setattr(config, "settings", fake_settings)
    assert realworld._resolve_llm()[0] == "ollama"


def test_distance_tool_haversine():
    """distance 用 haversine 精确计算城市直线距离，不靠检索或模型记忆。"""
    from backend.tools.realworld import distance

    out = as_tool(distance).callable("广州", "北京")
    assert out["method"] == "haversine (great-circle)"
    assert 1850 <= out["distance_km"] <= 1920  # 广州-北京约 1888 km
    assert "公里" in out["summary"]

    # 别名与"市"后缀归一化
    out2 = as_tool(distance).callable("广州市", "魔都")
    assert out2["city1"] == "广州"
    assert out2["city2"] == "上海"

    # 同一城市距离为 0
    assert as_tool(distance).callable("深圳", "深圳")["distance_km"] == 0.0

    # 未知城市不编造距离
    out3 = as_tool(distance).callable("火星", "北京")
    assert out3["distance_km"] is None
    assert "无法计算" in out3["summary"]


def test_weather_tool_parses_open_meteo(monkeypatch):
    """天气工具解析 Open-Meteo 的 daily 数据，返回结构化 5 天预报。"""
    import io
    import json as jsonlib
    from backend.tools import realworld

    realworld._weather_cache.clear()
    payload = {
        "daily": {
            "time": ["2026-12-02", "2026-12-03"],
            "weather_code": [0, 61],
            "temperature_2m_max": [26.3, 28.8],
            "temperature_2m_min": [18.0, 19.5],
        }
    }

    class FakeResp:
        def read(self):
            return jsonlib.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class FakeOpener:
        def open(self, req, timeout=None):
            return FakeResp()

    monkeypatch.setattr(realworld.urllib.request, "build_opener", lambda *a, **k: FakeOpener())
    out = realworld.weather("广州", 5)
    assert out["source"] == "open-meteo"
    assert len(out["days"]) == 2
    assert out["days"][0]["weather"] == "晴"
    assert out["days"][1]["weather"] == "小雨"
    assert "℃" in out["summary"]
    assert realworld.weather("广州", 5).get("cached") is True
