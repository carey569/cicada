"""博查 Web Search 适配器：请求格式、结果解析、错误映射（用 httpx.MockTransport，不联网）。"""

import json
from datetime import UTC, datetime

import httpx
import pytest

from cicada.assistant.adapters.web_search import STATUS_MESSAGES, UNAVAILABLE, BochaWebSearch
from cicada.assistant.app.ports import WebSearchFailed

URL = "https://api.bocha.cn/v1/web-search"


def bocha(handler: httpx.MockTransport) -> BochaWebSearch:
    return BochaWebSearch("sk-test", url=URL, transport=handler)


async def test_request_and_parse() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "code": 200,
                "log_id": "x",
                "msg": None,
                "data": {
                    "_type": "SearchResponse",
                    "webPages": {
                        "value": [
                            {
                                "name": " 合肥天气 ",
                                "url": "https://www.weather.com.cn/a",
                                "siteName": "中国天气网",
                                "snippet": "片段",
                                "summary": "摘要更长",
                                "datePublished": "2026-12-10T08:00:00+08:00",
                                "dateLastCrawled": "2026-12-10T08:00:00Z",
                            },
                            {
                                "name": "无摘要",
                                "url": "http://example.com/b",
                                "snippet": "只有片段",
                            },
                            {"name": "坏链接", "url": "javascript:alert(1)", "snippet": "x"},
                            {
                                "name": "没时区",
                                "url": "https://c.example",
                                "datePublished": "2026-12-10",
                            },
                            "不是对象",
                        ]
                    },
                },
            },
        )

    pages = await bocha(httpx.MockTransport(handle)).search(
        "合肥 天气", freshness="oneDay", count=8
    )
    [request] = seen
    assert request.headers["Authorization"] == "Bearer sk-test"
    assert json.loads(request.content) == {
        "query": "合肥 天气",
        "freshness": "oneDay",
        "summary": True,
        "count": 8,
    }
    assert [(p.title, p.site, p.content) for p in pages] == [
        ("合肥天气", "中国天气网", "摘要更长"),
        ("无摘要", "example.com", "只有片段"),
        ("没时区", "c.example", ""),
    ]
    assert pages[0].published_at == datetime(2026, 12, 10, tzinfo=UTC)
    assert pages[1].published_at is None
    assert pages[2].published_at is None


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_http_errors(status: int) -> None:
    transport = httpx.MockTransport(
        lambda r: httpx.Response(status, json={"code": str(status), "message": "x"})
    )
    with pytest.raises(WebSearchFailed) as info:
        await bocha(transport).search("q", freshness="noLimit", count=8)
    assert str(info.value) == STATUS_MESSAGES.get(status, UNAVAILABLE)


async def test_network_error_bad_json_and_error_code() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    for transport in (
        httpx.MockTransport(boom),
        httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")),
        httpx.MockTransport(lambda r: httpx.Response(200, json={"code": 500, "msg": "内部错误"})),
    ):
        with pytest.raises(WebSearchFailed, match=UNAVAILABLE):
            await bocha(transport).search("q", freshness="noLimit", count=8)


async def test_unexpected_shape_returns_nothing() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"code": 200, "data": {}}))
    assert await bocha(transport).search("q", freshness="noLimit", count=8) == []
