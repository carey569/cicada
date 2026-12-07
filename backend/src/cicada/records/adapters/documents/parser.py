"""``DocumentParser`` 的实现：pypdf 抽文字、pypdfium2 渲染扫描页、python-docx、纯文本解码。

解析第三方格式都是阻塞调用，放线程里执行；只在 worker 进程里调用（加工流水线）。
"""

import asyncio
import io
import logging
import zipfile
from collections.abc import Sequence

import docx
import pypdfium2 as pdfium  # type: ignore[import-untyped]  # 库没有提供类型信息
from docx.table import Table
from pypdf import PasswordType, PdfReader
from pypdf.errors import PdfReadError, PyPdfError

from cicada.records.app.errors import PermanentProcessingError
from cicada.records.app.ports import DocumentPage, ParsedDocument

logger = logging.getLogger(__name__)

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
RENDER_MAX_SIDE = 2048
JPEG_QUALITY = 85
CELL_SEPARATOR = " | "


def decode_text(data: bytes) -> str:
    """依次尝试 UTF-8（含 BOM）、GB18030；都失败时按 UTF-8 并替换无法解码的字节。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_pdf(data: bytes) -> ParsedDocument:
    """逐页抽文字；加密且空密码打不开时 ``encrypted=True``。"""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                if reader.decrypt("") == PasswordType.NOT_DECRYPTED:
                    return ParsedDocument(format="pdf", encrypted=True)
            except (PyPdfError, NotImplementedError) as err:
                logger.info("PDF 解密失败：%s", err)
                return ParsedDocument(format="pdf", encrypted=True)
        pages = []
        for number, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except (PyPdfError, ValueError, KeyError, TypeError) as err:
                logger.info("PDF 第 %s 页抽文字失败：%s", number, err)
                text = ""
            pages.append(DocumentPage(page=number, text=text))
    except (PdfReadError, PyPdfError, ValueError) as err:
        raise PermanentProcessingError("UNSUPPORTED_MEDIA_TYPE", "PDF 文件已损坏") from err
    return ParsedDocument(format="pdf", pages=tuple(pages))


def _table_text(table: Table) -> list[str]:
    lines = []
    for row in table.rows:
        cells = [cell.text.strip() for cell in row.cells]
        if any(cells):
            lines.append(CELL_SEPARATOR.join(cells))
    return lines


def parse_docx(data: bytes) -> ParsedDocument:
    """按文档顺序取段落和表格（单元格用「 | 」分隔）。"""
    try:
        document = docx.Document(io.BytesIO(data))
        lines: list[str] = []
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                lines.extend(_table_text(block))
            elif block.text.strip():
                lines.append(block.text.strip())
    except (zipfile.BadZipFile, ValueError, KeyError, OSError, SyntaxError) as err:
        raise PermanentProcessingError("UNSUPPORTED_MEDIA_TYPE", "DOCX 文件已损坏") from err
    return ParsedDocument(format="docx", text="\n".join(lines))


def render_pdf_pages(
    data: bytes, pages: Sequence[int], max_side: int = RENDER_MAX_SIDE
) -> list[bytes]:
    """把这些页（从 1 开始）渲染成 JPEG，长边缩放到 ``max_side`` 像素。"""
    images: list[bytes] = []
    document = pdfium.PdfDocument(data)
    try:
        for number in pages:
            page = document[number - 1]
            try:
                width, height = page.get_size()
                scale = max_side / max(width, height, 1)
                bitmap = page.render(scale=scale)
                image = bitmap.to_pil().convert("RGB")
                out = io.BytesIO()
                image.save(out, format="JPEG", quality=JPEG_QUALITY)
                images.append(out.getvalue())
            finally:
                page.close()
    finally:
        document.close()
    return images


class LocalDocumentParser:
    """在线程里解析。"""

    async def parse(self, data: bytes, mime: str) -> ParsedDocument:
        """解析 PDF / DOCX / 纯文本。"""
        if mime == PDF_MIME:
            return await asyncio.to_thread(parse_pdf, data)
        if mime == DOCX_MIME:
            return await asyncio.to_thread(parse_docx, data)
        return ParsedDocument(format="plain", text=await asyncio.to_thread(decode_text, data))

    async def render_pages(self, data: bytes, pages: Sequence[int]) -> list[bytes]:
        """渲染扫描页。

        Raises:
            PermanentProcessingError: PDF 无法渲染。
        """
        try:
            return await asyncio.to_thread(render_pdf_pages, data, list(pages))
        except pdfium.PdfiumError as err:
            raise PermanentProcessingError("UNSUPPORTED_MEDIA_TYPE", "PDF 页面无法渲染") from err
