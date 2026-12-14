"""上传文件校验：按文件头识别真实类型（白名单）、大小上限、解压炸弹检查、文件名清洗。

不信任扩展名和浏览器给的 ``Content-Type``。白名单（设计 §8.1）：

| 类别 | 真实类型（``mime`` 取值，与平台 ``FileStorage`` 存进 ``files.mime`` 的一致） |
|---|---|
| 音频 | ``video/webm``（浏览器录音的 WebM）、``video/mp4``、``audio/mp4``（M4A）、``audio/ogg``、``audio/x-wav``、``audio/mpeg`` |
| 图片 | ``image/jpeg``、``image/png``（含 ``image/apng``）、``image/webp``、``image/gif``、``image/heic``（iPhone 原图） |
| 文档 | ``application/pdf``、DOCX、``text/plain``、``text/markdown`` |

文本（TXT / MD）必须整份能按 UTF-8 解码、不含 NUL；开头像 HTML / SVG / XML 的一律拒绝
（按 WHATWG MIME 嗅探规则，浏览器会把它们当网页）。SVG、HTML 能携带脚本，不收。

用法（records 的上传接口）::

    guard = UploadGuard(max_bytes=50 * MB, filename=upload.filename)
    stored = await files.save_stream(
        guard.wrap(chunks),  # 边收边查：超限、类型不对立即中止
        original_name=sanitize_filename(upload.filename),
        max_bytes=50 * MB,
        allowed_mimes=GUARDED_STORAGE_MIMES,  # 类型已由 guard 把关
    )
    upload_type = guard.result  # 真实类型和类别（文本时 FileStorage 记的是 octet-stream）
    await inspect_saved_upload(files.path_of(stored), upload_type)  # DOCX 解压、图片像素

超限抛平台的 ``FileTooLargeError``（或其子类 ``DecompressionLimitError``），类型不对抛平台的
``UnsupportedMediaTypeError``；由使用方登记为 ``FILE_TOO_LARGE``（413）、``UNSUPPORTED_MEDIA_TYPE``（415）。
"""

import asyncio
import codecs
import re
import unicodedata
import warnings
import zipfile
from collections.abc import AsyncIterable, AsyncIterator, Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import filetype
from PIL import Image, UnidentifiedImageError

from cicada.platform.files import OCTET_STREAM, FileTooLargeError, UnsupportedMediaTypeError
from cicada.platform.images import enable_heif

enable_heif()

MB = 1024 * 1024
DEFAULT_MAX_UPLOAD_BYTES = 50 * MB
SNIFF_BYTES = 8192
"""识别类型读取的文件头字节数（与 ``platform.files`` 一致）。"""
MAX_FILENAME_CHARS = 255
DOCX_MAX_ENTRIES = 1000
DOCX_MAX_UNCOMPRESSED_BYTES = 100 * MB
IMAGE_MAX_PIXELS = 50_000_000

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEXT_PLAIN = "text/plain"
TEXT_MARKDOWN = "text/markdown"
_MARKDOWN_SUFFIXES = (".md", ".markdown")


class UploadCategory(StrEnum):
    """上传文件的类别。"""

    AUDIO = "audio"
    IMAGE = "image"
    DOCUMENT = "document"


@dataclass(frozen=True)
class UploadType:
    """识别出的真实类型。

    Attributes:
        mime: 真实类型（二进制格式与 ``platform.files.detect_mime`` 的结果一致）。
        category: 类别。
        extension: 常用扩展名（不带点）。
    """

    mime: str
    category: UploadCategory
    extension: str

    @property
    def is_text(self) -> bool:
        """是否是文本（TXT / MD）。"""
        return self.mime in (TEXT_PLAIN, TEXT_MARKDOWN)


_A = UploadCategory.AUDIO
_I = UploadCategory.IMAGE
_D = UploadCategory.DOCUMENT
BINARY_UPLOAD_TYPES: Mapping[str, UploadType] = {
    "video/webm": UploadType("video/webm", _A, "webm"),
    "video/mp4": UploadType("video/mp4", _A, "mp4"),
    "audio/mp4": UploadType("audio/mp4", _A, "m4a"),
    "audio/ogg": UploadType("audio/ogg", _A, "ogg"),
    "audio/x-wav": UploadType("audio/x-wav", _A, "wav"),
    "audio/mpeg": UploadType("audio/mpeg", _A, "mp3"),
    "image/jpeg": UploadType("image/jpeg", _I, "jpg"),
    "image/png": UploadType("image/png", _I, "png"),
    "image/apng": UploadType("image/apng", _I, "png"),
    "image/webp": UploadType("image/webp", _I, "webp"),
    "image/gif": UploadType("image/gif", _I, "gif"),
    "image/heic": UploadType("image/heic", _I, "heic"),
    "application/pdf": UploadType("application/pdf", _D, "pdf"),
    DOCX_MIME: UploadType(DOCX_MIME, _D, "docx"),
}
"""``filetype`` 识别结果 → 允许的类型。不在这里的一律拒绝。"""

GUARDED_STORAGE_MIMES: frozenset[str] = frozenset({*BINARY_UPLOAD_TYPES, OCTET_STREAM})
"""用 ``UploadGuard`` 把过关后，传给 ``FileStorage.save_stream`` 的 ``allowed_mimes``
（``FileStorage`` 识别不了文本，会记成 ``application/octet-stream``）。"""

# WHATWG MIME Sniffing「HTML」规则里的标签，后面跟空白或 ">" 时浏览器会当成网页
_HTML_TAGS = (
    "!doctype html",
    "html",
    "head",
    "script",
    "iframe",
    "h1",
    "div",
    "font",
    "table",
    "a",
    "style",
    "title",
    "b",
    "body",
    "br",
    "p",
    "svg",
    "object",
    "embed",
)
_MARKUP_RE = re.compile(
    r"^\s*<(?:!--|\?xml|(?:" + "|".join(re.escape(t) for t in _HTML_TAGS) + r")[\s>/])",
    re.IGNORECASE,
)


class DecompressionLimitError(FileTooLargeError):
    """文件解压（或解码）后超过上限：DOCX 解压后太大、条目太多，图片像素太多。"""

    def __init__(self, message: str, *, limit: int) -> None:
        Exception.__init__(self, message)
        self.max_bytes = limit


# ---------------------------------------------------------------------------
# 类型识别
# ---------------------------------------------------------------------------


def looks_like_markup(text: str) -> bool:
    """开头是否像 HTML / SVG / XML（浏览器会当成网页的内容）。"""
    return _MARKUP_RE.match(text.lstrip("﻿")) is not None


def _text_type(filename: str | None) -> UploadType:
    if filename and filename.lower().endswith(_MARKDOWN_SUFFIXES):
        return UploadType(TEXT_MARKDOWN, _D, "md")
    return UploadType(TEXT_PLAIN, _D, "txt")


def _decode_head(head: bytes) -> str | None:
    """文件头按 UTF-8 解码（容忍末尾被截断的多字节字符）；含 NUL 或不是 UTF-8 时返回 None。"""
    if b"\x00" in head:
        return None
    try:
        return codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
    except UnicodeDecodeError:
        return None


def detect_upload_type(head: bytes, *, filename: str | None = None) -> UploadType:
    """按文件头（前 ``SNIFF_BYTES`` 字节）识别真实类型并检查白名单。

    文本只看开头；整份文件是否是合法 UTF-8 要用 ``UploadGuard`` 边收边查。

    Args:
        head: 文件开头的字节。
        filename: 客户端给的文件名，只用来在 TXT 和 MD 之间二选一（不影响是否接受）。

    Raises:
        UnsupportedMediaTypeError: 不在白名单（含 HTML、SVG、空文件、识别不出的二进制）。
    """
    if not head:
        raise UnsupportedMediaTypeError("application/x-empty")
    kind = filetype.guess(head)
    if kind is not None:
        found = BINARY_UPLOAD_TYPES.get(str(kind.mime))
        if found is None:
            raise UnsupportedMediaTypeError(str(kind.mime))
        return found
    text = _decode_head(head)
    if text is None:
        raise UnsupportedMediaTypeError(OCTET_STREAM)
    if looks_like_markup(text):
        raise UnsupportedMediaTypeError("text/html")
    return _text_type(filename)


class UploadGuard:
    """包住上传的字节流，边收边检查：大小上限、真实类型白名单、文本的 UTF-8 / NUL。

    一次上传用一个实例。流读完后 ``result`` 给出识别结果。
    """

    def __init__(
        self,
        *,
        max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        allowed: Collection[UploadCategory] = tuple(UploadCategory),
        filename: str | None = None,
    ) -> None:
        """创建检查器。

        Args:
            max_bytes: 大小上限（字节）。
            allowed: 允许的类别。
            filename: 客户端给的文件名（只用于区分 TXT / MD）。
        """
        self.max_bytes = max_bytes
        self._allowed = frozenset(allowed)
        self._filename = filename
        self._size = 0
        self._head = bytearray()
        self._type: UploadType | None = None
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._text_ok = True
        self._done = False

    @property
    def size(self) -> int:
        """已经收到的字节数。"""
        return self._size

    @property
    def result(self) -> UploadType:
        """识别出的类型（流读完后才有）。"""
        if not self._done or self._type is None:
            raise RuntimeError("上传流还没有读完")
        return self._type

    def _feed_text(self, chunk: bytes) -> None:
        if not self._text_ok or (self._type is not None and not self._type.is_text):
            return
        if b"\x00" in chunk:
            self._text_ok = False
            return
        try:
            self._decoder.decode(chunk, final=False)
        except UnicodeDecodeError:
            self._text_ok = False

    def _identify(self) -> UploadType:
        found = detect_upload_type(bytes(self._head), filename=self._filename)
        if found.category not in self._allowed:
            raise UnsupportedMediaTypeError(found.mime)
        return found

    def _check_text(self, *, final: bool) -> None:
        if self._type is None or not self._type.is_text:
            return
        if final and self._text_ok:
            try:
                self._decoder.decode(b"", final=True)
            except UnicodeDecodeError:
                self._text_ok = False
        if not self._text_ok:
            raise UnsupportedMediaTypeError(OCTET_STREAM)

    async def wrap(self, chunks: AsyncIterable[bytes]) -> AsyncIterator[bytes]:
        """逐块检查后原样交出。

        Raises:
            FileTooLargeError: 超过 ``max_bytes``。
            UnsupportedMediaTypeError: 类型不在白名单，或文本中途出现 NUL / 非 UTF-8。
        """
        async for chunk in chunks:
            if not chunk:
                continue
            self._size += len(chunk)
            if self._size > self.max_bytes:
                raise FileTooLargeError(self.max_bytes)
            self._feed_text(chunk)
            if self._type is None and len(self._head) < SNIFF_BYTES:
                self._head.extend(chunk[: SNIFF_BYTES - len(self._head)])
                if len(self._head) >= SNIFF_BYTES:
                    self._type = self._identify()
            self._check_text(final=False)
            yield chunk
        if self._type is None:
            self._type = self._identify()
        self._check_text(final=True)
        self._done = True


# ---------------------------------------------------------------------------
# 保存后的深度检查（需要完整文件）
# ---------------------------------------------------------------------------


def check_docx_archive(
    path: Path,
    *,
    max_entries: int = DOCX_MAX_ENTRIES,
    max_uncompressed_bytes: int = DOCX_MAX_UNCOMPRESSED_BYTES,
) -> None:
    """DOCX：解压前检查条目数和解压后总大小，必须含 ``word/document.xml``（阻塞调用）。

    Raises:
        DecompressionLimitError: 条目太多或解压后太大。
        UnsupportedMediaTypeError: 不是合法的 zip，或缺少 ``word/document.xml``。
    """
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, OSError) as err:
        raise UnsupportedMediaTypeError(DOCX_MIME) from err
    if len(infos) > max_entries:
        raise DecompressionLimitError(
            f"文档包含的条目超过 {max_entries} 个", limit=max_uncompressed_bytes
        )
    total = sum(info.file_size for info in infos)
    if total > max_uncompressed_bytes:
        raise DecompressionLimitError(
            f"文档解压后超过 {max_uncompressed_bytes / MB:g} MB 上限", limit=max_uncompressed_bytes
        )
    if "word/document.xml" not in {info.filename for info in infos}:
        raise UnsupportedMediaTypeError(DOCX_MIME)


def check_image_pixels(path: Path, *, max_pixels: int = IMAGE_MAX_PIXELS) -> tuple[int, int]:
    """读图片头拿到宽高（不解码像素），超过像素上限就拒绝（阻塞调用）。返回 (宽, 高)。

    Raises:
        DecompressionLimitError: 像素超过上限。
        UnsupportedMediaTypeError: Pillow 打不开。
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                width, height = image.size
    except Image.DecompressionBombError as err:
        raise DecompressionLimitError(f"图片像素超过 {max_pixels} 上限", limit=max_pixels) from err
    except (UnidentifiedImageError, OSError) as err:
        raise UnsupportedMediaTypeError("image/unknown") from err
    if width * height > max_pixels:
        raise DecompressionLimitError(f"图片像素超过 {max_pixels} 上限", limit=max_pixels)
    return width, height


def check_text_file(path: Path) -> None:
    """TXT / MD：整份能按 UTF-8 解码、不含 NUL（阻塞调用；``UploadGuard`` 已经边收边查过）。

    Raises:
        UnsupportedMediaTypeError: 不是合法的 UTF-8 文本。
    """
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(64 * 1024):
                if b"\x00" in chunk:
                    raise UnsupportedMediaTypeError(OCTET_STREAM)
                decoder.decode(chunk, final=False)
            decoder.decode(b"", final=True)
    except UnicodeDecodeError as err:
        raise UnsupportedMediaTypeError(OCTET_STREAM) from err


async def inspect_saved_upload(path: Path, upload_type: UploadType) -> None:
    """按类型做需要完整文件的检查（在线程里执行）：DOCX 解压限制、图片像素上限、文本编码。

    音频时长（≤ 20 分钟）、PDF 页数由 records 在转码 / 解析时检查，不在这里。

    Raises:
        DecompressionLimitError: 解压后超限。
        UnsupportedMediaTypeError: 文件损坏或内容与类型不符。
    """
    if upload_type.mime == DOCX_MIME:
        await asyncio.to_thread(check_docx_archive, path)
    elif upload_type.category is UploadCategory.IMAGE:
        await asyncio.to_thread(check_image_pixels, path)
    elif upload_type.is_text:
        await asyncio.to_thread(check_text_file, path)


# ---------------------------------------------------------------------------
# 文件名
# ---------------------------------------------------------------------------


def sanitize_filename(name: str | None) -> str | None:
    """清洗客户端给的原始文件名，只用于展示和下载时的 ``Content-Disposition``。

    去掉路径（只留最后一段）、控制字符和不可见的格式字符（如 RTL 覆盖符），去掉首尾空白，
    截到 255 个字符。**永远不要用它拼存储路径**（存储按 sha256 命名）。清洗后为空返回 None。
    """
    if not name:
        return None
    base = re.split(r"[\\/]", name)[-1]
    cleaned = "".join(ch for ch in base if unicodedata.category(ch) not in ("Cc", "Cf"))
    cleaned = cleaned.strip()
    if cleaned in ("", ".", ".."):
        return None
    return cleaned[:MAX_FILENAME_CHARS]
