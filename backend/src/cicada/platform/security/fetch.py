"""安全抓取：给 records 的链接抓取等「访问用户给出的地址」的场景用。

``SafeFetcher.fetch(url)`` 做的事：

- 每一跳都经过 ``GuardedTransport``（SSRF 检查、固定 IP、连接后复核）；
- 不让 httpx 自动跟随重定向，手动处理，最多 5 跳，每跳重新检查；
- 连接超时 5 秒、整体超时 15 秒（含解析、全部跳转和读取）；
- 流式读取，按**解压后**的字节数限制大小（默认 10 MB；可按内容类型单独设置，如 PDF 50 MB），
  只接受 ``gzip`` / ``deflate`` 压缩并自己限量解压，防压缩炸弹；
- 固定的 User-Agent，不带 Cookie 和任何鉴权头，不转发用户浏览器的任何头。

非 2xx 响应不读正文（``body`` 为空），由调用方按状态码决定是否重试。
"""

import asyncio
import logging
import zlib
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

import httpx

from cicada.platform.security.ssrf import (
    ContentDecodingError,
    FetchConnectionError,
    FetchError,
    FetchTimeoutError,
    GuardedTransport,
    Resolver,
    ResponseTooLargeError,
    SsrfPolicy,
    TooManyRedirectsError,
    UnsupportedContentTypeError,
    system_resolver,
    url_host,
)

logger = logging.getLogger(__name__)

MB = 1024 * 1024
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
"""常见浏览器的 User-Agent（部分站点对非浏览器请求返回空页）。"""
DEFAULT_ACCEPT = "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.5"
_ACCEPT_ENCODING = "gzip, deflate"


@dataclass(frozen=True)
class FetchLimits:
    """抓取的上限。

    Attributes:
        max_redirects: 最多跟随几次重定向。
        connect_timeout: 解析 + 连接的超时（秒）。
        total_timeout: 整个抓取（含全部跳转和读取）的超时（秒）。
        max_bytes: 解压后正文的默认上限（字节）。
    """

    max_redirects: int = 5
    connect_timeout: float = 10.0  # 大陆服务器访问境外网站时 TLS 握手常常要好几秒
    total_timeout: float = 15.0
    max_bytes: int = 10 * MB


@dataclass(frozen=True)
class FetchResult:
    """一次抓取的结果。

    Attributes:
        url: 请求的地址。
        final_url: 跟随重定向后的最终地址。
        status_code: 最终响应的状态码。
        content_type: 媒体类型（小写、不含参数，如 ``text/html``）；响应没有时为空字符串。
        charset: ``Content-Type`` 里的 charset（小写）；没有时为 None。
        headers: 最终响应的响应头（键小写）。
        body: 解压后的正文；非 2xx 响应为空。
        redirects: 依次跳转到的地址。
    """

    url: str
    final_url: str
    status_code: int
    content_type: str
    charset: str | None
    headers: Mapping[str, str]
    body: bytes
    redirects: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        """是否 2xx。"""
        return 200 <= self.status_code < 300


def parse_content_type(value: str | None) -> tuple[str, str | None]:
    """``text/html; charset=UTF-8`` → ``("text/html", "utf-8")``。"""
    if not value:
        return "", None
    media_type, _, params = value.partition(";")
    charset = None
    for param in params.split(";"):
        key, _, val = param.partition("=")
        if key.strip().lower() == "charset" and val.strip():
            charset = val.strip().strip('"').lower()
    return media_type.strip().lower(), charset


class _BoundedDecoder:
    """按 ``Content-Encoding`` 限量解压：解压后超过 ``limit`` 立即抛错，不会先解出一大块再计数。"""

    def __init__(self, encoding: str, limit: int) -> None:
        self._limit = limit
        self._size = 0
        self._parts: list[bytes] = []
        self._deflate = False
        self._started = False
        self._z: zlib._Decompress | None
        if encoding in ("", "identity"):
            self._z = None
        elif encoding in ("gzip", "x-gzip"):
            self._z = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            self._z = zlib.decompressobj()
            self._deflate = True
        else:
            raise ContentDecodingError(detail=f"Content-Encoding {encoding!r}")

    def _append(self, data: bytes) -> None:
        self._size += len(data)
        if self._size > self._limit:
            raise ResponseTooLargeError(detail=f"超过 {self._limit} 字节")
        if data:
            self._parts.append(data)

    def _decompress(self, data: bytes) -> None:
        assert self._z is not None  # noqa: S101  调用方已判断
        buffer = data
        while buffer and not self._z.eof:
            self._append(self._z.decompress(buffer, self._limit - self._size + 1))
            buffer = self._z.unconsumed_tail

    def feed(self, data: bytes) -> None:
        if self._z is None:
            self._append(data)
            return
        first = not self._started
        self._started = True
        try:
            self._decompress(data)
        except zlib.error as err:
            if not (first and self._deflate):
                raise ContentDecodingError(detail=str(err)) from err
            # 有的服务器 deflate 发的是不带 zlib 头的原始数据
            self._z = zlib.decompressobj(-zlib.MAX_WBITS)
            try:
                self._decompress(data)
            except zlib.error as raw_err:
                raise ContentDecodingError(detail=str(raw_err)) from raw_err

    def finish(self) -> bytes:
        if self._z is not None:
            try:
                self._append(self._z.flush(self._limit - self._size + 1))
            except zlib.error as err:
                raise ContentDecodingError(detail=str(err)) from err
        return b"".join(self._parts)


class SafeFetcher:
    """带 SSRF 防护和大小、时间上限的 HTTP GET。一个进程建一个，用完 ``aclose``。

    用法::

        fetcher = SafeFetcher()
        try:
            result = await fetcher.fetch(
                url,
                max_bytes_by_type={"application/pdf": 50 * MB},
                allowed_content_types={
                    "text/html",
                    "application/xhtml+xml",
                    "text/plain",
                    "application/pdf",
                },
            )
        except FetchError as err:  # err.transient 决定是否重试；str(err) 给用户看
            ...
    """

    def __init__(
        self,
        *,
        policy: SsrfPolicy | None = None,
        limits: FetchLimits | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """创建抓取器。

        Args:
            policy: SSRF 规则（允许的端口等）。
            limits: 跳转次数、超时、默认大小上限。
            user_agent: 请求的 User-Agent。
            resolver: 域名解析函数（测试里换成假的）。
            transport: 真正发请求的传输层（测试里用 ``httpx.MockTransport``）；外面总会包一层
                ``GuardedTransport``。
        """
        self._policy = policy or SsrfPolicy()
        self._limits = limits or FetchLimits()
        self._transport = GuardedTransport(
            policy=self._policy,
            resolver=resolver,
            inner=transport,
            resolve_timeout=self._limits.connect_timeout,
        )
        self._client = httpx.AsyncClient(
            transport=self._transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self._limits.total_timeout, connect=self._limits.connect_timeout),
            headers={"User-Agent": user_agent},
        )

    async def aclose(self) -> None:
        """关闭连接池。"""
        await self._client.aclose()

    async def __aenter__(self) -> "SafeFetcher":
        """``async with SafeFetcher() as fetcher``。"""
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """关闭连接池。"""
        await self.aclose()

    async def fetch(
        self,
        url: str,
        *,
        accept: str = DEFAULT_ACCEPT,
        max_bytes: int | None = None,
        max_bytes_by_type: Mapping[str, int] | None = None,
        allowed_content_types: Collection[str] | None = None,
    ) -> FetchResult:
        """GET 一个用户给出的地址。

        Args:
            url: 地址（只允许 http/https）。
            accept: ``Accept`` 请求头。
            max_bytes: 解压后正文的上限；None 时用 ``FetchLimits.max_bytes``。
            max_bytes_by_type: 按媒体类型单独设置上限，如 ``{"application/pdf": 50 * MB}``。
            allowed_content_types: 2xx 响应只接受这些媒体类型（None 表示不限），否则抛
                ``UnsupportedContentTypeError``，不读正文。

        Raises:
            BlockedUrlError: 被 SSRF 规则拦截（任何一跳）。
            TooManyRedirectsError: 跳转超过上限。
            ResponseTooLargeError: 正文（解压后）超过上限。
            FetchTimeoutError: 超时。
            FetchConnectionError: 解析或连接失败。
            UnsupportedContentTypeError: 内容类型不在 ``allowed_content_types`` 里。
            ContentDecodingError: 压缩编码不支持或解不开。
        """
        limit = max_bytes or self._limits.max_bytes
        try:
            async with asyncio.timeout(self._limits.total_timeout):
                return await self._fetch(
                    url,
                    accept=accept,
                    limit=limit,
                    limits_by_type=max_bytes_by_type or {},
                    allowed=allowed_content_types,
                )
        except TimeoutError as err:
            raise FetchTimeoutError(detail=f"超过 {self._limits.total_timeout} 秒") from err
        except FetchError as err:
            logger.info("抓取失败 %s：%s", type(err).__name__, err.detail)
            raise
        finally:
            self._client.cookies.clear()  # 不在两次抓取之间保留任何 Cookie

    async def _fetch(
        self,
        url: str,
        *,
        accept: str,
        limit: int,
        limits_by_type: Mapping[str, int],
        allowed: Collection[str] | None,
    ) -> FetchResult:
        current = self._policy.check_url(url)
        redirects: list[str] = []
        while True:
            request = self._client.build_request(
                "GET", current, headers={"Accept": accept, "Accept-Encoding": _ACCEPT_ENCODING}
            )
            response = await self._send(request)
            try:
                if response.is_redirect:
                    if len(redirects) >= self._limits.max_redirects:
                        raise TooManyRedirectsError(detail=f"超过 {self._limits.max_redirects} 跳")
                    current = self._policy.check_url(current.join(response.headers["location"]))
                    redirects.append(str(current))
                    continue
                return await self._read(
                    url, current, response, redirects, limit, limits_by_type, allowed
                )
            finally:
                await response.aclose()

    async def _send(self, request: httpx.Request) -> httpx.Response:
        try:
            return await self._client.send(request, stream=True)
        except httpx.TimeoutException as err:
            raise FetchTimeoutError(detail=f"{url_host(request.url)}: {err!r}") from err
        except httpx.TransportError as err:
            raise FetchConnectionError(detail=f"{url_host(request.url)}: {err!r}") from err

    async def _read(
        self,
        url: str,
        final_url: httpx.URL,
        response: httpx.Response,
        redirects: list[str],
        default_limit: int,
        limits_by_type: Mapping[str, int],
        allowed: Collection[str] | None,
    ) -> FetchResult:
        content_type, charset = parse_content_type(response.headers.get("content-type"))
        body = b""
        if response.is_success:
            if allowed is not None and content_type not in allowed:
                raise UnsupportedContentTypeError(content_type)
            limit = limits_by_type.get(content_type, default_limit)
            body = await self._read_body(response, limit)
        return FetchResult(
            url=url,
            final_url=str(final_url),
            status_code=response.status_code,
            content_type=content_type,
            charset=charset,
            headers={key.lower(): value for key, value in response.headers.items()},
            body=body,
            redirects=tuple(redirects),
        )

    async def _read_body(self, response: httpx.Response, limit: int) -> bytes:
        encoding = response.headers.get("content-encoding", "").strip().lower()
        declared = response.headers.get("content-length", "")
        if encoding in ("", "identity") and declared.isdigit() and int(declared) > limit:
            raise ResponseTooLargeError(detail=f"Content-Length {declared} > {limit}")
        if response.is_stream_consumed:
            # 内层传输层已经把正文读进内存（只有自定义 / 测试传输层会这样），httpx 已解压
            if len(response.content) > limit:
                raise ResponseTooLargeError(detail=f"超过 {limit} 字节")
            return response.content
        decoder = _BoundedDecoder(encoding, limit)
        raw_size = 0
        try:
            async for chunk in response.aiter_raw():
                raw_size += len(chunk)
                if raw_size > limit:
                    raise ResponseTooLargeError(detail=f"超过 {limit} 字节")
                decoder.feed(chunk)
        except httpx.TimeoutException as err:
            raise FetchTimeoutError(detail=repr(err)) from err
        except httpx.TransportError as err:
            raise FetchConnectionError(detail=repr(err)) from err
        return decoder.finish()
