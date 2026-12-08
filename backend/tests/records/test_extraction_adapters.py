"""正文提取的适配器（真实依赖）：PDF / DOCX / 纯文本解析、PDF 渲染、ffmpeg 转码与切段、网页抓取。"""

import asyncio
import io
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
import pytest
from PIL import Image

from cicada.platform.security.fetch import SafeFetcher
from cicada.records.adapters.documents.parser import LocalDocumentParser, decode_text
from cicada.records.adapters.media.ffmpeg import FfmpegTranscoder
from cicada.records.adapters.web.fetcher import TrafilaturaFetcher, extract_html
from cicada.records.app.errors import (
    LinkFetchError,
    PermanentProcessingError,
    TransientProcessingError,
)
from cicada.records.app.ports import AudioFormat, StoredUpload, WebFile, WebPage
from tests.records.support import make_audio, make_docx, make_encrypted_pdf, make_pdf

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# -- 文档 ------------------------------------------------------------------------


async def test_pdf_text_pages_and_blank_page() -> None:
    parser = LocalDocumentParser()
    parsed = await parser.parse(make_pdf(["Hello World\nSecond line", None]), "application/pdf")
    assert parsed.format == "pdf"
    assert not parsed.encrypted
    assert [p.page for p in parsed.pages] == [1, 2]
    assert "Hello World" in parsed.pages[0].text
    assert parsed.pages[1].text.strip() == ""


async def test_encrypted_and_broken_pdf() -> None:
    parser = LocalDocumentParser()
    assert (await parser.parse(make_encrypted_pdf(), "application/pdf")).encrypted
    with pytest.raises(PermanentProcessingError):
        await parser.parse(b"%PDF-1.4 garbage", "application/pdf")


async def test_render_scanned_pages_to_jpeg() -> None:
    images = await LocalDocumentParser().render_pages(make_pdf(["text", None, None]), [2, 3])
    assert len(images) == 2
    with Image.open(io.BytesIO(images[0])) as image:
        assert image.format == "JPEG"
        assert max(image.size) == 2048


async def test_docx_paragraphs_and_tables_in_order() -> None:
    data = make_docx(["第一段", "", "第二段"], table=[["姓名", "金额"], ["张三", "100"]])
    parsed = await LocalDocumentParser().parse(data, DOCX)
    assert parsed.format == "docx"
    assert parsed.text == "第一段\n第二段\n姓名 | 金额\n张三 | 100"
    with pytest.raises(PermanentProcessingError):
        await LocalDocumentParser().parse(b"PK\x03\x04 broken", DOCX)


def test_plain_text_decoding() -> None:
    assert decode_text("﻿你好".encode()) == "你好"
    assert decode_text("中文 GB18030".encode("gb18030")) == "中文 GB18030"
    assert decode_text(b"\xff\xfe\xfa ok").endswith("ok")


async def test_plain_and_markdown_parse() -> None:
    parsed = await LocalDocumentParser().parse("# 标题\n正文".encode(), "text/markdown")
    assert parsed.format == "plain"
    assert parsed.text == "# 标题\n正文"


# -- ffmpeg ----------------------------------------------------------------------


async def probe_stream(path: Path) -> dict[str, str]:
    """ffprobe 读第一条音轨的编码、采样率、声道数。"""
    process = await asyncio.create_subprocess_exec(
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=codec_name,sample_rate,channels",
        "-of",
        "default=noprint_wrappers=1",
        str(path),
        stdout=asyncio.subprocess.PIPE,
    )
    stdout, _ = await process.communicate()
    return dict(line.split("=", 1) for line in stdout.decode().split())


def is_mp3(data: bytes) -> bool:
    """ID3 标签开头，或直接是 MPEG 音频帧（帧同步 11 位全 1）。"""
    return data[:3] == b"ID3" or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0)


async def test_transcode_webm_to_ogg_opus(tmp_path: Path) -> None:
    source = tmp_path / "voice.webm"
    await make_audio(source, seconds=1.5)
    work = tmp_path / "tmp"
    transcoder = FfmpegTranscoder(work)
    audio = await transcoder.transcode(source, fmt="ogg_opus", max_seconds=1260)
    assert audio.format == "ogg_opus"
    (segment,) = audio.segments
    assert segment.data[:4] == b"OggS"
    assert segment.start_ms == 0
    assert audio.duration_seconds is not None
    assert 1.0 < audio.duration_seconds < 2.5
    assert segment.duration_ms == round(audio.duration_seconds * 1000)
    assert list(work.iterdir()) == []  # 临时文件已删除


async def test_transcode_to_mp3_16k_mono(tmp_path: Path) -> None:
    source = tmp_path / "voice.webm"
    await make_audio(source, seconds=1.5)
    transcoder = FfmpegTranscoder(tmp_path / "tmp")
    assert transcoder.formats[0] == "mp3"
    audio = await transcoder.transcode(source, fmt="mp3", max_seconds=1260, segment_seconds=300)
    (segment,) = audio.segments
    assert is_mp3(segment.data)
    out = tmp_path / "out.mp3"
    out.write_bytes(segment.data)
    assert await probe_stream(out) == {"codec_name": "mp3", "sample_rate": "16000", "channels": "1"}
    assert len(segment.data) < 1.5 * 32_000 / 8 * 1.5  # 约 32 kbps


@pytest.mark.parametrize(("fmt", "magic"), [("mp3", None), ("ogg_opus", b"OggS"), ("wav", b"RIFF")])
async def test_long_audio_is_split_into_segments(
    tmp_path: Path, fmt: AudioFormat, magic: bytes | None
) -> None:
    source = tmp_path / "long.wav"
    await make_audio(source, seconds=5, fmt="wav")
    work = tmp_path / "tmp"
    audio = await FfmpegTranscoder(work).transcode(
        source, fmt=fmt, max_seconds=60, segment_seconds=2
    )
    assert audio.format == fmt
    assert audio.duration_seconds is not None
    assert abs(audio.duration_seconds - 5) < 0.2
    assert len(audio.segments) == 3
    starts = [s.start_ms for s in audio.segments]
    durations = [s.duration_ms or 0 for s in audio.segments]
    assert starts[0] == 0
    assert starts[1:] == [starts[0] + durations[0], starts[1] + durations[1]]
    assert all(d <= 2200 for d in durations)
    assert abs(sum(durations) - 5000) < 200
    for segment in audio.segments:
        assert is_mp3(segment.data) if magic is None else segment.data.startswith(magic)
    assert list(work.iterdir()) == []


async def test_slightly_longer_audio_is_not_split(tmp_path: Path) -> None:
    source = tmp_path / "voice.wav"
    await make_audio(source, seconds=2.5, fmt="wav")
    audio = await FfmpegTranscoder(tmp_path / "tmp").transcode(
        source, fmt="mp3", max_seconds=60, segment_seconds=2
    )
    assert len(audio.segments) == 1  # 只多出不到 1 秒，不切


async def test_transcode_limits_duration_and_rejects_garbage(tmp_path: Path) -> None:
    source = tmp_path / "long.wav"
    await make_audio(source, seconds=4, fmt="wav")
    transcoder = FfmpegTranscoder(tmp_path / "tmp")
    audio = await transcoder.transcode(source, fmt="ogg_opus", max_seconds=2)
    assert audio.duration_seconds is not None
    assert audio.duration_seconds <= 2.2
    broken = tmp_path / "broken.webm"
    broken.write_bytes(b"\x1a\x45\xdf\xa3 not really webm")
    with pytest.raises(PermanentProcessingError) as caught:
        await transcoder.transcode(broken, fmt="mp3", max_seconds=10)
    assert caught.value.code == "UNSUPPORTED_MEDIA_TYPE"


async def test_transcode_timeout_and_missing_binary(tmp_path: Path) -> None:
    source = tmp_path / "voice.wav"
    await make_audio(source, seconds=1, fmt="wav")
    with pytest.raises(TransientProcessingError):
        await FfmpegTranscoder(tmp_path, ffmpeg="/nonexistent/ffmpeg").transcode(
            source, fmt="mp3", max_seconds=10
        )
    with pytest.raises(TransientProcessingError):
        await FfmpegTranscoder(tmp_path, timeout_seconds=0.0001).transcode(
            source, fmt="mp3", max_seconds=10
        )
    assert await FfmpegTranscoder(tmp_path).duration(tmp_path / "missing.ogg") is None


# -- 网页抓取 -----------------------------------------------------------------------

ARTICLE = (
    "<html><head><title>倒数排名融合（RRF）原理</title>"
    '<meta property="og:site_name" content="示例站">'
    '<meta name="author" content="张三">'
    '<link rel="canonical" href="https://example.com/rrf"></head><body>'
    "<article><h1>倒数排名融合（RRF）原理</h1>"
    + "".join(f"<p>第{i}段：RRF 把多路检索的排名合并成一个结果，简单又稳定。</p>" for i in range(8))
    + "<table><tr><td>k</td><td>60</td></tr></table>"
    "</article><div id='comments'><p>评论：写得好</p></div></body></html>"
)

Handler = Callable[[httpx.Request], httpx.Response]


async def _resolve(host: str, port: int) -> list[str]:
    table = {"example.com": ["93.184.216.34"], "intranet.example": ["10.0.0.8"]}
    if host not in table:
        raise OSError("NXDOMAIN")
    return table[host]


class MemoryFiles:
    """只实现抓取用到的 ``save_fetched``。"""

    def __init__(self) -> None:
        self.saved: list[tuple[bytes, str | None]] = []

    async def save_fetched(self, data: bytes, *, filename: str | None, mime: str) -> StoredUpload:
        if not data.startswith(b"%PDF"):
            from cicada.records.domain.errors import UnsupportedMediaTypeError

            raise UnsupportedMediaTypeError("application/octet-stream")
        self.saved.append((data, filename))
        return StoredUpload(len(self.saved), "sha", mime, len(data), filename)


def make_web(handler: Handler) -> tuple[TrafilaturaFetcher, MemoryFiles]:
    files = MemoryFiles()
    safe = SafeFetcher(resolver=_resolve, transport=httpx.MockTransport(handler))
    return TrafilaturaFetcher(safe, files), files  # type: ignore[arg-type]  # 只用到 save_fetched


def respond(
    status: int, body: bytes = b"", headers: Mapping[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(status, headers=headers, content=body)


async def test_fetch_html_extracts_article_and_metadata() -> None:
    fetcher, _ = make_web(
        lambda r: respond(200, ARTICLE.encode(), {"Content-Type": "text/html; charset=utf-8"})
    )
    page = await fetcher.fetch("https://example.com/rrf")
    assert isinstance(page, WebPage)
    assert "RRF 把多路检索的排名合并" in page.text
    assert "评论：写得好" not in page.text
    assert page.title == "倒数排名融合（RRF）原理"
    assert page.site_name == "示例站"
    assert page.final_url == "https://example.com/rrf"


async def test_fetch_html_without_charset_header_detects_encoding() -> None:
    body = ARTICLE.replace("<head>", '<head><meta charset="gbk">').encode("gbk")
    fetcher, _ = make_web(lambda r: respond(200, body, {"Content-Type": "text/html"}))
    page = await fetcher.fetch("https://example.com/gbk")
    assert isinstance(page, WebPage)
    assert "排名合并" in page.text


async def test_fetch_pdf_and_plain_text() -> None:
    pdf = make_pdf(["Linked PDF"])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".pdf"):
            return respond(200, pdf, {"Content-Type": "application/pdf"})
        return respond(200, "纯文本内容\n".encode(), {"Content-Type": "text/plain"})

    fetcher, files = make_web(handler)
    result = await fetcher.fetch("https://example.com/docs/%E6%8A%A5%E5%91%8A.pdf")
    assert isinstance(result, WebFile)
    assert result.data == pdf
    assert files.saved == [(pdf, "报告.pdf")]
    text_page = await fetcher.fetch("https://example.com/readme.txt")
    assert isinstance(text_page, WebPage)
    assert text_page.text == "纯文本内容"


@pytest.mark.parametrize(
    ("handler", "blocked", "transient"),
    [
        (lambda r: respond(404), False, False),
        (lambda r: respond(403), False, False),
        (lambda r: respond(503), False, True),
        (lambda r: respond(429), False, True),
        (lambda r: respond(200, b"{}", {"Content-Type": "application/json"}), False, False),
        (lambda r: respond(302, headers={"Location": "http://intranet.example/"}), True, False),
    ],
)
async def test_fetch_failures_are_classified(
    handler: Handler, blocked: bool, transient: bool
) -> None:
    fetcher, _ = make_web(handler)
    with pytest.raises(LinkFetchError) as caught:
        await fetcher.fetch("https://example.com/x")
    assert caught.value.blocked is blocked
    assert caught.value.transient is transient


async def test_fetch_blocks_internal_and_connection_errors_are_transient() -> None:
    fetcher, _ = make_web(lambda r: respond(200))
    with pytest.raises(LinkFetchError) as blocked:
        await fetcher.fetch("http://127.0.0.1/admin")
    assert blocked.value.blocked
    assert str(blocked.value) == "这个地址不允许访问"

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    fetcher, _ = make_web(broken)
    with pytest.raises(LinkFetchError) as failed:
        await fetcher.fetch("https://example.com/x")
    assert failed.value.transient


async def test_fetch_pdf_that_is_not_pdf_fails() -> None:
    fetcher, _ = make_web(lambda r: respond(200, b"<html>", {"Content-Type": "application/pdf"}))
    with pytest.raises(LinkFetchError):
        await fetcher.fetch("https://example.com/fake.pdf")


def test_extract_html_of_empty_page() -> None:
    page = extract_html("<html><body><script>app()</script></body></html>", "https://e.com")
    assert page.text == ""
