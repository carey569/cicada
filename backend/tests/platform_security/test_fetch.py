"""安全抓取：重定向逐跳检查、跳转上限、大小上限（含压缩炸弹）、超时、请求头。"""

import asyncio
import gzip
import zlib
from collections.abc import AsyncIterator, Callable, Mapping, Sequence

import httpx
import pytest

from cicada.platform.security.fetch import FetchLimits, SafeFetcher, parse_content_type
from cicada.platform.security.ssrf import (
    BlockedUrlError,
    ContentDecodingError,
    FetchConnectionError,
    FetchTimeoutError,
    ResponseTooLargeError,
    TooManyRedirectsError,
    UnsupportedContentTypeError,
)

PUBLIC = {
    "example.com": ["93.184.216.34"],
    "other.example": ["93.184.216.35"],
    "internal.test": ["192.168.1.10"],
}
Handler = Callable[[httpx.Request], httpx.Response]


def resolver(table: Mapping[str, Sequence[str]] = PUBLIC):  # type: ignore[no-untyped-def]
    async def resolve(host: str, port: int) -> list[str]:
        if host not in table:
            raise OSError("NXDOMAIN")
        return list(table[host])

    return resolve


def make_fetcher(handler: Handler, **limits: float) -> SafeFetcher:
    return SafeFetcher(
        limits=FetchLimits(**limits),  # type: ignore[arg-type]
        resolver=resolver(),
        transport=httpx.MockTransport(handler),
    )


class ChunkedStream(httpx.AsyncByteStream):
    """没有 Content-Length 的流式响应体。"""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def streamed(
    status: int, body: bytes = b"", headers: Mapping[str, str] | None = None
) -> httpx.Response:
    """像真实网络一样未读取的响应体（MockTransport 里用 content= 会被 httpx 预先读完并解压）。"""
    return httpx.Response(status, headers=headers, stream=ChunkedStream([body]))


async def test_fetch_html() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return streamed(
            200,
            "<html>你好</html>".encode("gbk"),
            {"Content-Type": "text/html; charset=GBK", "Set-Cookie": "sid=1"},
        )

    async with make_fetcher(handler) as fetcher:
        result = await fetcher.fetch("https://example.com/page#top")
        again = await fetcher.fetch("https://example.com/page")
    assert result.ok
    assert result.final_url == "https://example.com/page"
    assert result.content_type == "text/html"
    assert result.charset == "gbk"
    assert result.body.decode("gbk") == "<html>你好</html>"
    assert result.redirects == ()
    assert again.ok
    first, second = seen
    assert first.headers["host"] == "example.com"
    assert first.headers["user-agent"].startswith("Mozilla/5.0")
    assert first.headers["accept-encoding"] == "gzip, deflate"
    assert "cookie" not in second.headers  # 不在两次抓取之间保留 Cookie


async def test_follows_public_redirects_and_relative_locations() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host, path = request.headers["host"], request.url.path
        if (host, path) == ("example.com", "/a"):
            return httpx.Response(301, headers={"Location": "https://other.example/b"})
        if (host, path) == ("other.example", "/b"):
            return httpx.Response(302, headers={"Location": "/c?x=1"})
        return streamed(200, f"{host}{path}".encode(), {"Content-Type": "text/plain"})

    async with make_fetcher(handler) as fetcher:
        result = await fetcher.fetch("http://example.com/a")
    assert result.body == b"other.example/c"
    assert result.final_url == "https://other.example/c?x=1"
    assert result.redirects == ("https://other.example/b", "https://other.example/c?x=1")


@pytest.mark.parametrize(
    "location",
    [
        "http://10.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://internal.test/",  # 域名解析到内网
        "http://localhost:80/",
        "file:///etc/passwd",
        "http://example.com:6379/",
    ],
)
async def test_redirect_to_internal_blocked(location: str) -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"Location": location})

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(BlockedUrlError) as info:
            await fetcher.fetch("http://example.com/")
    assert not info.value.transient
    assert hosts == ["93.184.216.34"]  # 内网那一跳没有发出去


async def test_redirect_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        step = int(request.url.path.strip("/") or 0)
        if step < 6:
            return httpx.Response(302, headers={"Location": f"/{step + 1}"})
        return streamed(200, b"end")

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(TooManyRedirectsError):
            await fetcher.fetch("http://example.com/0")  # 需要 6 跳
        result = await fetcher.fetch("http://example.com/1")  # 5 跳正好
    assert result.body == b"end"
    assert len(result.redirects) == 5


async def test_too_large_by_content_length() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return streamed(200, b"x" * 1001, {"Content-Type": "text/html", "Content-Length": "1001"})

    async with make_fetcher(handler, max_bytes=1000) as fetcher:
        with pytest.raises(ResponseTooLargeError) as info:
            await fetcher.fetch("http://example.com/")
    assert str(info.value) == "网页太大"


async def test_too_large_streamed_without_length() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=ChunkedStream([b"x" * 600, b"y" * 600]))

    async with make_fetcher(handler, max_bytes=1000) as fetcher:
        with pytest.raises(ResponseTooLargeError):
            await fetcher.fetch("http://example.com/")


async def test_gzip_bomb_stopped_after_decompression_limit() -> None:
    bomb = gzip.compress(b"\0" * (11 * 1024 * 1024))
    assert len(bomb) < 50_000

    def handler(request: httpx.Request) -> httpx.Response:
        return streamed(200, bomb, {"Content-Type": "text/html", "Content-Encoding": "gzip"})

    async with make_fetcher(handler) as fetcher:  # 默认上限 10 MB
        with pytest.raises(ResponseTooLargeError):
            await fetcher.fetch("http://example.com/")


def _raw_deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


@pytest.mark.parametrize(
    ("encoding", "encode"),
    [("gzip", gzip.compress), ("deflate", zlib.compress), ("deflate", _raw_deflate)],
)
async def test_compressed_bodies_decoded(encoding: str, encode: Callable[[bytes], bytes]) -> None:
    payload = "正文 ".encode() * 200
    body = encode(payload)

    def handler(request: httpx.Request) -> httpx.Response:
        return streamed(200, body, {"Content-Encoding": encoding})

    async with make_fetcher(handler) as fetcher:
        result = await fetcher.fetch("http://example.com/")
    assert result.body == payload


async def test_preread_body_from_custom_transport() -> None:
    """内层传输层返回已读完的响应时，同样检查大小。"""

    def handler(request: httpx.Request) -> httpx.Response:
        size = 900 if request.url.path == "/small" else 1100
        return httpx.Response(200, content=b"x" * size)

    async with make_fetcher(handler, max_bytes=1000) as fetcher:
        assert len((await fetcher.fetch("http://example.com/small")).body) == 900
        with pytest.raises(ResponseTooLargeError):
            await fetcher.fetch("http://example.com/big")


async def test_unsupported_encoding() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return streamed(200, b"\x1b", {"Content-Encoding": "br"})

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(ContentDecodingError):
            await fetcher.fetch("http://example.com/")


async def test_limits_by_content_type_and_allowed_types() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        kind = {"/doc.pdf": "application/pdf", "/img": "image/png"}.get(
            request.url.path, "text/html"
        )
        return streamed(200, b"x" * 3000, {"Content-Type": kind})

    allowed = {"text/html", "application/pdf"}
    async with make_fetcher(handler, max_bytes=1000) as fetcher:
        pdf = await fetcher.fetch(
            "http://example.com/doc.pdf",
            max_bytes_by_type={"application/pdf": 5000},
            allowed_content_types=allowed,
        )
        assert len(pdf.body) == 3000
        with pytest.raises(ResponseTooLargeError):
            await fetcher.fetch(
                "http://example.com/page",
                max_bytes_by_type={"application/pdf": 5000},
                allowed_content_types=allowed,
            )
        with pytest.raises(UnsupportedContentTypeError) as info:
            await fetcher.fetch("http://example.com/img", allowed_content_types=allowed)
    assert info.value.content_type == "image/png"


async def test_error_status_returned_without_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return streamed(503, b"busy", {"Content-Type": "text/html"})

    async with make_fetcher(handler) as fetcher:
        result = await fetcher.fetch("http://example.com/")
    assert result.status_code == 503
    assert not result.ok
    assert result.body == b""


async def test_total_timeout() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    async with make_fetcher(handler, total_timeout=0.2) as fetcher:  # type: ignore[arg-type]
        with pytest.raises(FetchTimeoutError) as info:
            await fetcher.fetch("http://example.com/")
    assert info.value.transient
    assert str(info.value) == "访问超时"


async def test_connection_errors_are_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(FetchConnectionError) as info:
            await fetcher.fetch("http://example.com/")
        assert info.value.transient
        with pytest.raises(FetchConnectionError):
            await fetcher.fetch("http://unknown.example/")  # 解析失败


async def test_blocked_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("不应该发出请求")

    async with make_fetcher(handler) as fetcher:
        for url in ("file:///etc/passwd", "http://127.0.0.1/", "http://internal.test/"):
            with pytest.raises(BlockedUrlError):
                await fetcher.fetch(url)


def test_parse_content_type() -> None:
    assert parse_content_type('Text/HTML; Charset="UTF-8"') == ("text/html", "utf-8")
    assert parse_content_type(None) == ("", None)
    assert parse_content_type("application/pdf") == ("application/pdf", None)
