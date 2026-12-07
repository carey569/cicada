"""``WebPageFetcher`` 的实现：平台的 ``SafeFetcher``（SSRF 检查、手动跳转、大小和时间上限）+ trafilatura。

- ``text/html``、``application/xhtml+xml`` → trafilatura 抽正文和元数据（在线程里执行）：
  不要评论区、保留表格、偏向召回；
- ``application/pdf`` → 存入文件存储，交给 PDF 流程；
- ``text/plain`` → 直接用正文；
- 其它类型、4xx、正文为空 → 不可重试的抓取失败；超时、连接失败、5xx、429 → 可重试。
"""

import asyncio
import logging
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

import trafilatura

from cicada.platform.security.fetch import SafeFetcher
from cicada.platform.security.ssrf import BlockedUrlError, FetchError
from cicada.records.app.errors import LinkFetchError
from cicada.records.app.ports import FileStore, WebFile, WebPage
from cicada.records.domain.errors import UnsupportedMediaTypeError

logger = logging.getLogger(__name__)

MB = 1024 * 1024
HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
PDF_TYPE = "application/pdf"
TEXT_TYPE = "text/plain"
ALLOWED_TYPES = frozenset({*HTML_TYPES, PDF_TYPE, TEXT_TYPE})


def _decode(body: bytes, charset: str | None) -> str:
    for encoding in (charset, "utf-8", "gb18030"):
        if not encoding:
            continue
        try:
            return body.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


def _filename_from_url(url: str) -> str | None:
    name = PurePosixPath(unquote(urlsplit(url).path)).name
    return name or None


def extract_html(html: str | bytes, url: str) -> WebPage:
    """trafilatura 抽正文和元数据（阻塞调用，放线程里执行）。"""
    document = trafilatura.bare_extraction(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        favor_recall=True,
        with_metadata=True,
    )
    if document is None or isinstance(document, dict):
        return WebPage(final_url=url, text="")
    return WebPage(
        final_url=url,
        text=(document.text or "").strip(),
        title=document.title or None,
        site_name=document.sitename or None,
        author=document.author or None,
        published_at=document.date or None,
        canonical_url=document.url or None,
    )


class TrafilaturaFetcher:
    """抓链接并抽正文。"""

    def __init__(
        self,
        fetcher: SafeFetcher,
        files: FileStore,
        *,
        max_html_bytes: int = 10 * MB,
        max_pdf_bytes: int = 50 * MB,
    ) -> None:
        self._fetcher = fetcher
        self._files = files
        self._max_html = max_html_bytes
        self._max_pdf = max_pdf_bytes

    async def fetch(self, url: str) -> WebPage | WebFile:
        """抓取。

        Raises:
            LinkFetchError: 被拦截（``blocked``）、可重试的失败（``transient``）或不可重试的失败。
        """
        try:
            result = await self._fetcher.fetch(
                url,
                max_bytes=self._max_html,
                max_bytes_by_type={PDF_TYPE: self._max_pdf},
                allowed_content_types=ALLOWED_TYPES,
            )
        except BlockedUrlError as err:
            raise LinkFetchError(str(err), blocked=True) from err
        except FetchError as err:
            raise LinkFetchError(str(err), transient=err.transient) from err
        if not result.ok:
            status = result.status_code
            raise LinkFetchError(f"网页返回 {status}", transient=status >= 500 or status == 429)
        if result.content_type == PDF_TYPE:
            try:
                stored = await self._files.save_fetched(
                    result.body, filename=_filename_from_url(result.final_url), mime=PDF_TYPE
                )
            except UnsupportedMediaTypeError as err:
                raise LinkFetchError("链接指向的文件不是有效的 PDF") from err
            return WebFile(final_url=result.final_url, file=stored, data=result.body)
        if result.content_type == TEXT_TYPE:
            return WebPage(
                final_url=result.final_url, text=_decode(result.body, result.charset).strip()
            )
        # 响应头没给 charset 时把字节交给 trafilatura，由它按 <meta charset> 等识别编码
        html: str | bytes = _decode(result.body, result.charset) if result.charset else result.body
        page = await asyncio.to_thread(extract_html, html, result.final_url)
        return WebPage(
            final_url=result.final_url,
            text=page.text,
            title=page.title,
            site_name=page.site_name,
            author=page.author,
            published_at=page.published_at,
            canonical_url=page.canonical_url,
        )
