"""文件下载的安全响应头。"""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse

from cicada.platform.security.downloads import (
    content_disposition,
    download_headers,
    file_download_response,
    stream_download_response,
)

COMMON = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "private, no-store",
}


@pytest.mark.parametrize(
    ("mime", "content_type", "inline"),
    [
        ("application/pdf", "application/pdf", False),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", None, False),
        ("text/plain", "text/plain; charset=utf-8", False),
        ("text/markdown", "text/markdown; charset=utf-8", False),
        ("image/jpeg", "image/jpeg", True),
        ("image/png", "image/png", True),
        ("image/webp", "image/webp", True),
        ("image/gif", "image/gif", True),
        ("audio/ogg", "audio/ogg", True),
        ("audio/mpeg", "audio/mpeg", True),
        ("video/webm", "video/webm", True),
        ("image/svg+xml", "image/svg+xml", False),
        ("text/html", "text/html; charset=utf-8", False),
        ("not a mime\r\nX-Evil: 1", "application/octet-stream", False),
    ],
)
def test_download_headers(mime: str, content_type: str | None, inline: bool) -> None:
    headers = download_headers(mime, "文件.bin")
    for key, value in COMMON.items():
        assert headers[key] == value
    assert headers["Content-Type"] == (content_type or mime)
    assert headers["Content-Disposition"].startswith("inline;" if inline else "attachment;")


def test_inline_can_be_forced_off() -> None:
    assert download_headers("image/png", inline=False)["Content-Disposition"] == "attachment"


def test_content_disposition_filename_encoding() -> None:
    value = content_disposition('季度 "报告".pdf', inline=False)
    assert value == (
        'attachment; filename="download.pdf"; '
        "filename*=UTF-8''%E5%AD%A3%E5%BA%A6%20%22%E6%8A%A5%E5%91%8A%22.pdf"
    )
    assert content_disposition("../../a.txt", inline=True) == (
        "inline; filename=\"a.txt\"; filename*=UTF-8''a.txt"
    )
    assert content_disposition("中文", inline=False).startswith('attachment; filename="download";')
    assert content_disposition("周报 v2.docx", inline=False).startswith(
        'attachment; filename="__ v2.docx";'
    )
    assert content_disposition(None, inline=False) == "attachment"
    assert "\r" not in content_disposition("a\r\nSet-Cookie: x=1.txt", inline=False)


async def test_responses_carry_headers(tmp_path: Path) -> None:
    path = tmp_path / "f.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    app = FastAPI()

    @app.get("/file")
    async def file() -> FileResponse:
        return file_download_response(path, mime="application/pdf", filename="报告.pdf")

    @app.get("/export")
    async def export() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            yield b'{"records": []}'

        return stream_download_response(
            chunks(), mime="application/json", filename="cicada-export.json"
        )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        for url, content_type in (("/file", "application/pdf"), ("/export", "application/json")):
            response = await client.get(url)
            assert response.status_code == 200
            assert response.headers["content-type"] == content_type
            assert response.headers["content-disposition"].startswith("attachment;")
            for key, value in COMMON.items():
                assert response.headers[key] == value
            assert len(response.headers.get_list("content-type")) == 1
