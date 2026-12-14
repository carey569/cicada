"""上传校验：按文件头识别类型、白名单、边收边查、解压炸弹、像素上限、文件名清洗。"""

import io
import struct
import zipfile
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import docx
import pytest
from PIL import Image

from cicada.platform.db import Database
from cicada.platform.files import FileStorage, FileTooLargeError, UnsupportedMediaTypeError
from cicada.platform.security.uploads import (
    DOCX_MIME,
    GUARDED_STORAGE_MIMES,
    DecompressionLimitError,
    UploadCategory,
    UploadGuard,
    check_docx_archive,
    check_image_pixels,
    detect_upload_type,
    inspect_saved_upload,
    sanitize_filename,
)

PAD = b"\x00" * 64


def image_bytes(fmt: str, size: tuple[int, int] = (10, 10)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size).save(buffer, fmt)
    return buffer.getvalue()


def docx_bytes() -> bytes:
    buffer = io.BytesIO()
    document = docx.Document()
    document.add_paragraph("你好")
    document.save(buffer)
    return buffer.getvalue()


SAMPLES: dict[str, tuple[bytes, str, UploadCategory]] = {
    "webm": (
        bytes.fromhex("1A45DFA39F4286810142F7810142F2810442F381084282847765626D428781044285810218")
        + PAD,
        "video/webm",
        UploadCategory.AUDIO,
    ),
    "mp4": (
        b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + PAD,
        "video/mp4",
        UploadCategory.AUDIO,
    ),
    "m4a": (
        b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00M4A mp42isom" + PAD,
        "audio/mp4",
        UploadCategory.AUDIO,
    ),
    "ogg": (b"OggS\x00\x02" + PAD, "audio/ogg", UploadCategory.AUDIO),
    "wav": (
        b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + PAD,
        "audio/x-wav",
        UploadCategory.AUDIO,
    ),
    "mp3": (b"ID3\x03\x00\x00\x00\x00\x00\x00" + PAD, "audio/mpeg", UploadCategory.AUDIO),
    "jpeg": (image_bytes("JPEG"), "image/jpeg", UploadCategory.IMAGE),
    "png": (image_bytes("PNG"), "image/png", UploadCategory.IMAGE),
    "gif": (image_bytes("GIF"), "image/gif", UploadCategory.IMAGE),
    "webp": (image_bytes("WEBP"), "image/webp", UploadCategory.IMAGE),
    "heic": (image_bytes("HEIF"), "image/heic", UploadCategory.IMAGE),
    "pdf": (b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n", "application/pdf", UploadCategory.DOCUMENT),
    "docx": (docx_bytes(), DOCX_MIME, UploadCategory.DOCUMENT),
    "txt": ("第一行\n第二行 plain text\n".encode(), "text/plain", UploadCategory.DOCUMENT),
}


@pytest.mark.parametrize("name", list(SAMPLES))
def test_detects_allowed_types(name: str) -> None:
    data, mime, category = SAMPLES[name]
    found = detect_upload_type(data[:8192], filename="随便起的名字.jpg")
    assert found.mime == mime
    assert found.category is category


def test_markdown_by_filename_only_for_text() -> None:
    assert detect_upload_type(b"# Title\n", filename="note.MD").mime == "text/markdown"
    assert detect_upload_type(b"# Title\n", filename="note.txt").mime == "text/plain"
    assert detect_upload_type(SAMPLES["pdf"][0], filename="x.md").mime == "application/pdf"


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (b"<!DOCTYPE html><html><script>alert(1)</script></html>", "text/html"),
        (b"\n  <html><body>hi</body></html>", "text/html"),
        (b"<script>alert(1)</script>", "text/html"),
        (b"<!-- x --><p>hi</p>", "text/html"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "text/html"),
        (b'<?xml version="1.0"?><svg/>', "text/html"),
        ("\ufeff<HTML>".encode(), "text/html"),
        (b"MZ\x90\x00\x03" + PAD, "application/x-msdownload"),
        (_zip_bytes({"a.txt": b"hi"}), "application/zip"),
        (b"\x00\x01\x02 binary junk", "application/octet-stream"),
        (b"\xff\xfe\x00t\x00e", "application/octet-stream"),  # UTF-16
        (b"\xc3\x28 invalid utf-8", "application/octet-stream"),
        (image_bytes("TIFF"), "image/tiff"),
        (b"", "application/x-empty"),
    ],
)
def test_rejects_disallowed_types(data: bytes, mime: str) -> None:
    with pytest.raises(UnsupportedMediaTypeError) as info:
        detect_upload_type(data, filename="photo.jpg")  # 扩展名不起作用
    assert info.value.mime == mime


async def _chunks(data: bytes, size: int = 1000) -> AsyncIterator[bytes]:
    for start in range(0, len(data), size):
        yield data[start : start + size]


async def _drain(guard: UploadGuard, data: bytes, size: int = 1000) -> list[bytes]:
    return [chunk async for chunk in guard.wrap(_chunks(data, size))]


async def _collect(guard: UploadGuard, data: bytes, received: list[bytes]) -> None:
    async for chunk in guard.wrap(_chunks(data)):
        received.append(chunk)


async def test_guard_passes_valid_upload() -> None:
    data = SAMPLES["docx"][0]
    guard = UploadGuard(filename="a.docx")
    assert b"".join(await _drain(guard, data)) == data
    assert guard.result.mime == DOCX_MIME
    assert guard.size == len(data)
    text = UploadGuard(filename="长文.md")
    await _drain(text, ("中文段落。" * 5000).encode(), size=7)  # 多字节字符跨块
    assert text.result.mime == "text/markdown"


async def test_guard_stops_when_too_large() -> None:
    received: list[bytes] = []
    guard = UploadGuard(max_bytes=2500)
    with pytest.raises(FileTooLargeError):
        await _collect(guard, b"a" * 10_000, received)
    assert sum(map(len, received)) <= 2500


async def test_guard_rejects_text_that_turns_binary_later() -> None:
    head = b"plain text " * 1000  # 超过识别用的文件头长度
    for tail in (b"\x00\x00", b"\xc3\x28"):
        with pytest.raises(UnsupportedMediaTypeError):
            await _drain(UploadGuard(), head + tail)
    with pytest.raises(UnsupportedMediaTypeError):
        await _drain(UploadGuard(), "完整".encode()[:-1])  # 结尾是截断的多字节字符


async def test_guard_rejects_disallowed_category_early() -> None:
    received: list[bytes] = []
    guard = UploadGuard(allowed=[UploadCategory.AUDIO])
    with pytest.raises(UnsupportedMediaTypeError):
        await _collect(guard, SAMPLES["jpeg"][0] + b"\x00" * 20_000, received)
    assert sum(map(len, received)) < 20_000
    with pytest.raises(RuntimeError):
        _ = guard.result


async def test_guard_with_file_storage_cleans_temp(database: Database, tmp_path: Path) -> None:
    storage = FileStorage(tmp_path / "data", database.session_factory)
    storage.ensure_dirs()
    guard = UploadGuard(max_bytes=4000, filename="x.txt")
    with pytest.raises(FileTooLargeError):
        await storage.save_stream(
            guard.wrap(_chunks(b"t" * 10_000)),
            original_name="x.txt",
            max_bytes=4000,
            allowed_mimes=GUARDED_STORAGE_MIMES,
        )
    assert list(storage.tmp_dir.iterdir()) == []
    html = UploadGuard(filename="evil.jpg")
    with pytest.raises(UnsupportedMediaTypeError):
        await storage.save_stream(
            html.wrap(_chunks(b"<html><script>alert(1)</script></html>")),
            original_name="evil.jpg",
            max_bytes=4000,
            allowed_mimes=GUARDED_STORAGE_MIMES,
        )
    assert list(storage.tmp_dir.iterdir()) == []
    ok = UploadGuard(filename="note.txt")
    stored = await storage.save_stream(
        ok.wrap(_chunks("笔记".encode())),
        original_name="note.txt",
        max_bytes=4000,
        allowed_mimes=GUARDED_STORAGE_MIMES,
    )
    assert ok.result.mime == "text/plain"
    assert stored.size == len("笔记".encode())
    await inspect_saved_upload(storage.path_of(stored), ok.result)


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_docx_checks(tmp_path: Path) -> None:
    check_docx_archive(_write(tmp_path, "ok.docx", SAMPLES["docx"][0]))
    bomb = _zip_bytes({"word/document.xml": b"<w/>", "word/big.bin": b"\0" * (2 * 1024 * 1024)})
    with pytest.raises(DecompressionLimitError):
        check_docx_archive(_write(tmp_path, "bomb.docx", bomb), max_uncompressed_bytes=1024 * 1024)
    many = _zip_bytes({"word/document.xml": b"<w/>", **{f"f{i}": b"x" for i in range(10)}})
    with pytest.raises(DecompressionLimitError):
        check_docx_archive(_write(tmp_path, "many.docx", many), max_entries=10)
    missing = _zip_bytes({"[Content_Types].xml": b"<x/>", "word/other.xml": b"<w/>"})
    with pytest.raises(UnsupportedMediaTypeError):
        check_docx_archive(_write(tmp_path, "missing.docx", missing))
    with pytest.raises(UnsupportedMediaTypeError):
        check_docx_archive(_write(tmp_path, "broken.docx", b"PK\x03\x04garbage"))


def test_image_pixel_limit(tmp_path: Path) -> None:
    path = _write(tmp_path, "big.png", image_bytes("PNG", (200, 100)))
    assert check_image_pixels(path) == (200, 100)
    with pytest.raises(DecompressionLimitError):
        check_image_pixels(path, max_pixels=10_000)
    with pytest.raises(UnsupportedMediaTypeError):
        check_image_pixels(_write(tmp_path, "bad.png", b"\x89PNG\r\n\x1a\nbroken"))


async def test_inspect_saved_upload_dispatch(tmp_path: Path) -> None:
    bomb = _zip_bytes({"word/document.xml": b"<w/>", "big": b"\0" * (101 * 1024 * 1024)})
    path = _write(tmp_path, "bomb.docx", bomb)
    with pytest.raises(DecompressionLimitError, match="100 MB"):
        await inspect_saved_upload(path, detect_upload_type(bomb[:8192]))
    png = _write(tmp_path, "ok.png", image_bytes("PNG"))
    await inspect_saved_upload(png, detect_upload_type(png.read_bytes()))
    with pytest.raises(UnsupportedMediaTypeError):
        await inspect_saved_upload(_write(tmp_path, "t.txt", b"ok\x00"), detect_upload_type(b"ok"))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("报告.pdf", "报告.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\notes.txt", "notes.txt"),
        ("a\x00b\r\nc.txt", "abc.txt"),
        ("invoice\u202egpj.exe", "invoicegpj.exe"),  # RTL 覆盖符
        ("  spaced.md  ", "spaced.md"),
        ("x" * 300, "x" * 255),
        ("..", None),
        ("dir/", None),
        ("", None),
        (None, None),
    ],
)
def test_sanitize_filename(raw: str | None, expected: str | None) -> None:
    assert sanitize_filename(raw) == expected


def test_allowed_types_cover_samples() -> None:
    mimes: Sequence[str] = [mime for _, mime, _ in SAMPLES.values() if not mime.startswith("text/")]
    assert set(mimes) <= GUARDED_STORAGE_MIMES
