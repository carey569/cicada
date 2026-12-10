"""DeepSeek Search API 适配器：请求格式、结果解析、错误映射（用 httpx.MockTransport，不联网）。"""

import json
from datetime import date

import httpx
import pytest

from cicada.assistant.adapters.deepseek_search import (
    STATUS_MESSAGES,
    UNAVAILABLE,
    DeepSeekWebSearch,
)
from cicada.assistant.app.ports import WebSearchFailed

URL = "https://api.deepseek.com/v1/tools/search"


def deepseek(transport: httpx.MockTransport) -> DeepSeekWebSearch:
    return DeepSeekWebSearch("sk-test", url=URL, transport=transport)


async def test_request_and_parse() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": " 合肥天气预报 ",
                        "url": "http://www.weather.com.cn/weather/101220101.shtml",
                        "site_name": "中国天气网",
                        "summary": "摘要",
                        "snippet": "片段",
                        "date": "2026-12-10T08:00:00+08:00",
                        "rerank_score": 1.9,
                    },
                    {"title": "无摘要", "url": "https://example.com/b", "snippet": "只有片段"},
                    {"title": "坏链接", "url": "javascript:alert(1)", "summary": "x"},
                    {"title": "日期", "url": "https://c.example", "date": "2026-12-09"},
                    {"title": "坏日期", "url": "https://d.example", "date": "2026-13-40"},
                    "不是对象",
                ]
            },
        )

    pages = await deepseek(httpx.MockTransport(handle)).search("合肥 天气" * 30, count=8)
    [request] = seen
    assert request.headers["Authorization"] == "Bearer sk-test"
    sent = json.loads(request.content)
    assert sent["count"] == 8
    assert len(sent["query"]) == 128  # 接口上限
    assert [(p.title, p.site, p.content, p.published_on) for p in pages] == [
        ("合肥天气预报", "中国天气网", "摘要", date(2026, 12, 10)),
        ("无摘要", "example.com", "只有片段", None),
        ("日期", "c.example", "", date(2026, 12, 9)),
        ("坏日期", "d.example", "", None),
    ]


@pytest.mark.parametrize("status", [401, 402, 429, 500])
async def test_http_errors(status: int) -> None:
    body = {"error": {"message": "Your api key: ****test", "type": "x", "code": "x"}}
    transport = httpx.MockTransport(lambda r: httpx.Response(status, json=body))
    with pytest.raises(WebSearchFailed) as info:
        await deepseek(transport).search("q", count=8)
    assert str(info.value) == STATUS_MESSAGES.get(status, UNAVAILABLE)


async def test_network_error_and_bad_json() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    for transport in (
        httpx.MockTransport(boom),
        httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")),
    ):
        with pytest.raises(WebSearchFailed, match=UNAVAILABLE):
            await deepseek(transport).search("q", count=8)


async def test_unexpected_shape_returns_nothing() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": {}}))
    assert await deepseek(transport).search("q", count=8) == []
