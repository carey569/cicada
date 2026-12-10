"""``WebSearch`` 的实现：DeepSeek Search API（``POST /v1/tools/search``），和对话模型用同一个 API Key。

接口文档：https://api-docs.deepseek.com/api/search/ 。请求 ``query``（1–128 字）、``count``（1–50）；
响应 ``{"results": [...]}``，每条有 ``title``、``url``、``site_name``、``summary``、``snippet``、``date``。
按成功请求计费（约 0.75 美元 / 千次），空结果和失败不计费。错误响应是 OpenAI 风格的
``{"error": {"message", "type", "code"}}``；``message`` 里带着打码的密钥，不写进日志。
"""

import logging
import re
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from cicada.assistant.app.ports import WebPage, WebSearchFailed

logger = logging.getLogger(__name__)

DEFAULT_URL = "https://api.deepseek.com/v1/tools/search"
DEFAULT_TIMEOUT_S = 10.0
MAX_QUERY_CHARS = 128
STATUS_MESSAGES = {
    401: "联网搜索的密钥无效（用的是 DeepSeek 的 API Key），请检查配置",
    402: "DeepSeek 账户余额不足，联网搜索用不了，请到 DeepSeek 开放平台充值",
    429: "联网搜索太频繁，请稍后再试",
}
UNAVAILABLE = "联网搜索服务暂时不可用，请稍后再试"
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def _text(item: Mapping[str, Any], key: str) -> str:
    value = item.get(key)
    return value.strip() if isinstance(value, str) else ""


def _date(value: object) -> date | None:
    """``2026-12-10``、``2026-12-10T08:00:00+08:00`` 这类写法取日期部分；认不出为 None。"""
    if not isinstance(value, str):
        return None
    match = _DATE.match(value.strip())
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(0), "%Y-%m-%d").date()
    except ValueError:
        return None


def _page(item: Mapping[str, Any]) -> WebPage | None:
    url = _text(item, "url")
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    return WebPage(
        title=_text(item, "title"),
        url=url,
        site=_text(item, "site_name") or urlsplit(url).hostname or "",
        content=_text(item, "summary") or _text(item, "snippet"),
        published_on=_date(item.get("date")),
    )


def parse_pages(body: object) -> list[WebPage]:
    """从响应体里取出网页结果；结构不对时返回空列表。"""
    values = body.get("results") if isinstance(body, dict) else None
    if not isinstance(values, list):
        return []
    pages = [_page(item) for item in values if isinstance(item, dict)]
    return [page for page in pages if page is not None]


def _error_kind(response: httpx.Response) -> str:
    """错误响应里的 ``error.type``（不含密钥），给日志用。"""
    try:
        body = response.json()
    except ValueError:
        return "-"
    error = body.get("error") if isinstance(body, dict) else None
    kind = error.get("type") if isinstance(error, dict) else None
    return kind if isinstance(kind, str) else "-"


class DeepSeekWebSearch:
    """DeepSeek Search API。密钥只放在请求头里，不写日志。"""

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

    async def search(self, query: str, *, count: int) -> list[WebPage]:
        """搜索。

        Raises:
            WebSearchFailed: 网络错误、密钥无效、余额不足、太频繁或服务出错。
        """
        body = {"query": query[:MAX_QUERY_CHARS], "count": count}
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
            logger.warning(
                "联网搜索返回 HTTP %s（%s）", response.status_code, _error_kind(response)
            )
            raise WebSearchFailed(STATUS_MESSAGES.get(response.status_code, UNAVAILABLE))
        try:
            payload = response.json()
        except ValueError as err:
            logger.warning("联网搜索返回的不是 JSON")
            raise WebSearchFailed(UNAVAILABLE) from err
        return parse_pages(payload)
