"""文件下载的安全响应头（原文件 ``GET /records/{id}/file``、数据导出 ``POST /exports``）。

| 头 | 值 |
|---|---|
| ``Content-Type`` | 存库时识别出的真实类型（不是上传时客户端声明的） |
| ``Content-Disposition`` | 图片和音频 ``inline``（页面内预览、播放），其它一律 ``attachment``；文件名用 RFC 6266 的 ``filename*=UTF-8''…``，另给 ASCII 的 ``filename`` 兜底 |
| ``X-Content-Type-Options`` | ``nosniff`` |
| ``Content-Security-Policy`` | ``default-src 'none'; sandbox``：即使被当成页面打开也不能执行脚本、不能发请求 |
| ``Cross-Origin-Resource-Policy`` | ``same-origin`` |
| ``Cache-Control`` | ``private, no-store`` |

出错时仍返回统一响应体（由路由抛领域异常），只有成功时用这里的响应。
"""

import re
from collections.abc import AsyncIterable
from pathlib import Path
from urllib.parse import quote

from fastapi.responses import FileResponse, StreamingResponse

from cicada.platform.files import OCTET_STREAM
from cicada.platform.security.uploads import sanitize_filename

INLINE_MIMES: frozenset[str] = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/apng",
        "image/webp",
        "image/gif",
        "image/heic",
        # 浏览器录音的容器（上传白名单里只作为音频接受）
        "video/webm",
        "video/mp4",
    }
)
"""可以 ``inline`` 的类型（另外所有 ``audio/*`` 也是 inline）。SVG、HTML 永远不 inline。"""

DOWNLOAD_CSP = "default-src 'none'; sandbox"
_MIME_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")
_ASCII_SAFE = re.compile(r"[^A-Za-z0-9 ._()\[\]{}!#$%&'+,=@^~-]")


def is_inline_type(mime: str) -> bool:
    """这种类型是否用 ``inline``（图片、音频）。"""
    mime = mime.lower()
    return mime in INLINE_MIMES or mime.startswith("audio/")


def _safe_mime(mime: str) -> str:
    base = mime.split(";", 1)[0].strip().lower()
    return base if _MIME_RE.fullmatch(base) else OCTET_STREAM


def _ascii_fallback(name: str) -> str:
    """给不支持 ``filename*`` 的客户端的 ASCII 文件名；原名没有可用的 ASCII 字母数字时用 download。"""
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        stem, suffix = name, ""
    safe_stem = _ASCII_SAFE.sub("_", stem).strip()
    safe_suffix = _ASCII_SAFE.sub("_", suffix).strip()
    if not any(ch.isalnum() for ch in safe_stem):
        safe_stem = "download"
    if suffix and safe_suffix.isalnum():
        return f"{safe_stem}.{safe_suffix}"
    return safe_stem


def content_disposition(filename: str | None, *, inline: bool) -> str:
    """``Content-Disposition`` 的值（RFC 6266 / RFC 5987）。

    Args:
        filename: 下载时显示的文件名（会再清洗一次）；None 时不带文件名。
        inline: True 为 ``inline``，否则 ``attachment``。
    """
    disposition = "inline" if inline else "attachment"
    name = sanitize_filename(filename)
    if name is None:
        return disposition
    fallback = _ascii_fallback(name)
    encoded = quote(name, safe="")
    return f"{disposition}; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


def download_headers(
    mime: str, filename: str | None = None, *, inline: bool | None = None
) -> dict[str, str]:
    """文件下载响应的全部安全头。

    Args:
        mime: 存库时识别出的真实类型；格式不对时按 ``application/octet-stream`` 处理。
        filename: 下载时显示的文件名。
        inline: 强制 inline / attachment；None 时按类型决定（只有图片、音频 inline）。
    """
    content_type = _safe_mime(mime)
    if inline is None:
        inline = is_inline_type(content_type)
    header_type = (
        f"{content_type}; charset=utf-8" if content_type.startswith("text/") else content_type
    )
    return {
        "Content-Type": header_type,
        "Content-Disposition": content_disposition(filename, inline=inline),
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": DOWNLOAD_CSP,
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "private, no-store",
    }


def file_download_response(
    path: Path, *, mime: str, filename: str | None = None, inline: bool | None = None
) -> FileResponse:
    """磁盘上文件的下载响应（带全部安全头）。"""
    headers = download_headers(mime, filename, inline=inline)
    return FileResponse(path, media_type=headers["Content-Type"], headers=headers)


def stream_download_response(
    chunks: AsyncIterable[bytes],
    *,
    mime: str,
    filename: str | None = None,
    inline: bool | None = None,
) -> StreamingResponse:
    """流式生成内容（如数据导出）的下载响应（带全部安全头）。"""
    headers = download_headers(mime, filename, inline=inline)
    return StreamingResponse(chunks, media_type=headers["Content-Type"], headers=headers)
