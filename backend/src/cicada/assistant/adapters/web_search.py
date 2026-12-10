"""``WebSearch`` 的实现：博查 Web Search API（``POST /v1/web-search``，按次计费）。

接口文档：https://docs.bocha.cn/api/web-search 。结果在 ``data.webPages.value``，每条有 ``name``、
``url``、``siteName``、``snippet``、``summary``（请求时 ``summary=true`` 才有）、``datePublished``。
文档提醒 ``dateLastCrawled`` 实际是发布时间且时区标错，这里只用 ``datePublished``。
"""

import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from cicada.assistant.app.ports import WebPage, WebSearchFailed

logger = logging.getLogger(__name__)

DEFAULT_URL = "https://api.bocha.cn/v1/web-search"
DEFAULT_TIMEOUT_S = 10.0
STATUS_MESSAGES = {
    401: "联网搜索服务的密钥无效，请检查配置",
    403: "联网搜索服务余额不足，请到博查开放平台充值",
    429: "联网搜索太频繁，请稍后再试",
}
UNAVAILABLE = "联网搜索服务暂时不可用，请稍后再试"


def _published(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _text(item: Mapping[str, Any], key: str) -> str:
    value = item.get(key)
    return value.strip() if isinstance(value, str) else ""


def _page(item: Mapping[str, Any]) -> WebPage | None:
    url = _text(item, "url")
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    return WebPage(
        title=_text(item, "name"),
        url=url,
        site=_text(item, "siteName") or urlsplit(url).hostname or "",
        content=_text(item, "summary") or _text(item, "snippet"),
        published_at=_published(item.get("datePublished")),
    )


def parse_pages(body: object) -> list[WebPage]:
    """从响应体里取出网页结果；结构不对时返回空列表。"""
    data = body.get("data") if isinstance(body, dict) else None
    web_pages = data.get("webPages") if isinstance(data, dict) else None
    values = web_pages.get("value") if isinstance(web_pages, dict) else None
    if not isinstance(values, list):
        return []
    pages = [_page(item) for item in values if isinstance(item, dict)]
    return [page for page in pages if page is not None]


class BochaWebSearch:
    """博查 Web Search。密钥只放在请求头里，不写日志。"""

    def __init__(
        self,
        api_key: str,
        *,
        url: str = DEFAULT_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._url = url
        self._timeout_s = timeout_s
        self._transport = transport

    async def search(self, query: str, *, freshness: str, count: int) -> list[WebPage]:
        """搜索。

        Raises:
            WebSearchFailed: 网络错误、密钥无效、余额不足、太频繁或服务出错。
        """
        body = {"query": query, "freshness": freshness, "summary": True, "count": count}
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                response = await client.post(self._url, json=body, headers=headers)
        except httpx.HTTPError as err:
            logger.warning("联网搜索请求失败：%s", type(err).__name__)
            raise WebSearchFailed(UNAVAILABLE) from err
        if response.status_code != httpx.codes.OK:
            logger.warning("联网搜索返回 HTTP %s：%s", response.status_code, response.text[:200])
            raise WebSearchFailed(STATUS_MESSAGES.get(response.status_code, UNAVAILABLE))
        try:
            payload = response.json()
        except ValueError as err:
            logger.warning("联网搜索返回的不是 JSON")
            raise WebSearchFailed(UNAVAILABLE) from err
        code = payload.get("code") if isinstance(payload, dict) else None
        if code not in (None, 200, "200"):
            logger.warning("联网搜索返回错误 %s：%s", code, str(payload.get("msg"))[:200])
            raise WebSearchFailed(UNAVAILABLE)
        return parse_pages(payload)
