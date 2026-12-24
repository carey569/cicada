"""加工流水线阶段 1：按类型提取正文（详细设计 §6）。不开事务，只调用外部服务和本地解析。"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

from ..domain.errors import RecordFileMissingError
from ..domain.model import ContentSource, Record, RecordKind, RecordWarning
from .config import RecordsConfig
from .errors import LinkFetchError, PermanentProcessingError, TransientProcessingError
from .ports import (
    AudioFormat,
    AudioSegment,
    AudioTranscoder,
    DocumentParser,
    FileStore,
    ImageReader,
    ImageReading,
    Transcriber,
    Transcript,
    TranscriptSegment,
    WebFile,
    WebPageFetcher,
)

logger = logging.getLogger(__name__)

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEXT_MIMES = frozenset({"text/plain", "text/markdown"})
SCANNED_PAGE_MIN_CHARS = 30
"""某页去掉空白后少于这么多字，视为扫描页，要做 OCR。"""


@dataclass(frozen=True)
class Extraction:
    """提取结果。``attach_file_ids`` 是提取过程中新存的文件（链接指向的 PDF），写正文时一并挂接。"""

    content: str
    content_source: ContentSource
    meta_patch: dict[str, object] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    attach_file_ids: tuple[int, ...] = ()


_OCR_HEADING = "【图片文字】"
_DESCRIPTION_HEADING = "【画面描述】"


def format_image_content(reading: ImageReading) -> str:
    """图片识别结果 → 正文：先图片文字，再画面描述；没有文字时省略第一段。"""
    parts: list[str] = []
    if reading.ocr_text.strip():
        parts.append(f"{_OCR_HEADING}\n{reading.ocr_text.strip()}")
    if reading.description.strip():
        parts.append(f"{_DESCRIPTION_HEADING}\n{reading.description.strip()}")
    return "\n\n".join(parts)


def parse_image_content(content: str) -> tuple[str, str]:
    """``format_image_content`` 的反向：正文 → (图片文字, 画面描述)；没有对应段时为空串。"""
    head, found, tail = content.partition(_DESCRIPTION_HEADING)
    description = tail.strip() if found else ""
    head = head.strip()
    ocr_text = head[len(_OCR_HEADING) :].strip() if head.startswith(_OCR_HEADING) else ""
    return ocr_text, description


def _visible_chars(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


def choose_audio_format(
    wanted: Sequence[AudioFormat], available: Sequence[AudioFormat]
) -> AudioFormat:
    """转码目标：语音模型支持的格式里（按模型给的优先顺序）第一个转码器能产出的。

    Raises:
        PermanentProcessingError: 没有共同的格式（配置问题）。
    """
    for fmt in wanted:
        if fmt in available:
            return fmt
    raise PermanentProcessingError(
        "UNSUPPORTED_MEDIA_TYPE",
        f"语音模型要求的格式（{', '.join(wanted) or '无'}）转码器都不支持",
    )


def merge_transcripts(parts: Sequence[tuple[AudioSegment, Transcript]]) -> Transcript:
    """把逐段转写的结果拼成整段：正文按段换行拼接，分句时间加上段的起点。

    转写服务不给分句时间戳时（例如火山方舟的对话模型），有文字的段记成一句，覆盖整段。
    """
    texts: list[str] = []
    utterances: list[TranscriptSegment] = []
    log_ids: list[str] = []
    end_ms = 0
    for segment, transcript in parts:
        length = transcript.duration_ms or segment.duration_ms or 0
        text = transcript.text.strip()
        if text:
            texts.append(text)
        if transcript.utterances:
            utterances += [
                TranscriptSegment(
                    segment.start_ms + u.start_ms, segment.start_ms + u.end_ms, u.text
                )
                for u in transcript.utterances
            ]
        elif text:
            utterances.append(TranscriptSegment(segment.start_ms, segment.start_ms + length, text))
        if transcript.log_id:
            log_ids.append(transcript.log_id)
        end_ms = max(end_ms, segment.start_ms + length)
    return Transcript(
        text="\n".join(texts),
        duration_ms=end_ms,
        utterances=tuple(utterances),
        log_id=",".join(log_ids) or None,
    )


class ContentExtractor:
    """按记录类型分派：文字、链接、语音、图片、文件（PDF / DOCX / 纯文本 / 只存文件）。"""

    def __init__(
        self,
        *,
        files: FileStore,
        transcoder: AudioTranscoder,
        transcriber: Transcriber,
        fetcher: WebPageFetcher,
        images: ImageReader,
        documents: DocumentParser,
        config: RecordsConfig,
    ) -> None:
        self._files = files
        self._transcoder = transcoder
        self._transcriber = transcriber
        self._fetcher = fetcher
        self._images = images
        self._documents = documents
        self._config = config

    async def extract(self, record: Record, *, final_attempt: bool) -> Extraction:
        """提取正文。

        Raises:
            TransientProcessingError: 临时错误（链接抓取在最后一次尝试时降级为警告，不抛）。
            PermanentProcessingError: 不会好的错误（文件丢失、音频超长、无法解码）。
        """
        try:
            match record.kind:
                case RecordKind.TEXT | RecordKind.INSIGHT:
                    return Extraction(record.raw_text, ContentSource.RAW)
                case RecordKind.LINK:
                    return await self._link(record, final_attempt=final_attempt)
                case RecordKind.AUDIO:
                    return await self._audio(record)
                case RecordKind.IMAGE:
                    return await self._image(record)
                case RecordKind.FILE:
                    return await self._file(record)
        except RecordFileMissingError as err:
            raise PermanentProcessingError("RECORD_FILE_MISSING", "原文件不存在") from err

    # -- 链接 -----------------------------------------------------------------

    def _link_failure(self, record: Record, warning: str, reason: str) -> Extraction:
        url = record.source_url or ""
        return Extraction(
            content=url,
            content_source=ContentSource.WEB,
            meta_patch={"web": {"finalUrl": url, "error": reason}},
            warnings=[warning],
        )

    async def _link(self, record: Record, *, final_attempt: bool) -> Extraction:
        url = record.source_url or ""
        try:
            result = await self._fetcher.fetch(url)
        except LinkFetchError as err:
            if err.blocked:
                return self._link_failure(record, RecordWarning.LINK_FETCH_BLOCKED, str(err))
            if err.transient and not final_attempt:
                raise TransientProcessingError(str(err)) from err
            return self._link_failure(record, RecordWarning.LINK_FETCH_FAILED, str(err))
        if isinstance(result, WebFile):
            pdf = await self._pdf(result.data, record)
            web = {
                "finalUrl": result.final_url,
                "fileId": result.file.file_id,
                "file": {
                    "name": result.file.name,
                    "mime": result.file.mime,
                    "size": result.file.size,
                },
            }
            return Extraction(
                content=pdf.content,
                content_source=ContentSource.PDF_TEXT,
                meta_patch={**pdf.meta_patch, "web": web},
                warnings=pdf.warnings,
                attach_file_ids=(result.file.file_id,),
            )
        text = result.text.strip()
        web_meta: dict[str, object] = {
            "finalUrl": result.final_url,
            "title": result.title,
            "siteName": result.site_name,
            "author": result.author,
            "publishedAt": result.published_at,
            "canonicalUrl": result.canonical_url,
        }
        if not text:
            content = "\n".join(p for p in (result.title, url) if p)
            return Extraction(
                content=content,
                content_source=ContentSource.WEB,
                meta_patch={"web": {**web_meta, "error": "网页没有可读的正文"}},
                warnings=[RecordWarning.LINK_FETCH_FAILED],
            )
        title = (result.title or "").strip()
        if title and not text.startswith(title):
            text = f"{title}\n{text}"
        return Extraction(text, ContentSource.WEB, {"web": web_meta})

    # -- 语音 -----------------------------------------------------------------

    async def _audio(self, record: Record) -> Extraction:
        assert record.id is not None  # noqa: S101  已保存的记录
        assert record.file_id is not None  # noqa: S101  语音记录一定有文件
        path = await self._files.local_path(record.file_id)
        needs = self._transcriber.requirements
        audio = await self._transcoder.transcode(
            path,
            fmt=choose_audio_format(needs.formats, self._transcoder.formats),
            max_seconds=self._config.audio_transcode_seconds,
            segment_seconds=needs.segment_seconds,
        )
        if (
            audio.duration_seconds is not None
            and audio.duration_seconds > self._config.max_audio_seconds
        ):
            minutes = self._config.max_audio_seconds // 60
            raise PermanentProcessingError("AUDIO_TOO_LONG", f"录音超过 {minutes} 分钟")
        parts: list[tuple[AudioSegment, Transcript]] = []
        for segment in audio.segments:  # 逐段串行：并发由转写适配器限制，段数最多四五段
            result = await self._transcriber.transcribe(
                segment.data, audio.format, record_id=record.id, duration_ms=segment.duration_ms
            )
            parts.append((segment, result))
        transcript = merge_transcripts(parts)
        duration_ms = transcript.duration_ms or int((audio.duration_seconds or 0) * 1000)
        meta: dict[str, object] = {
            "asr": {
                "durationMs": duration_ms,
                "utterances": [
                    {"startMs": u.start_ms, "endMs": u.end_ms, "text": u.text}
                    for u in transcript.utterances
                ],
                "logId": transcript.log_id,
            }
        }
        text = transcript.text.strip()
        if not text:
            return Extraction("", ContentSource.ASR, meta, [RecordWarning.SILENT_AUDIO])
        return Extraction(text, ContentSource.ASR, meta)

    # -- 图片 -----------------------------------------------------------------

    async def _image(self, record: Record) -> Extraction:
        assert record.id is not None  # noqa: S101  已保存的记录
        assert record.file_id is not None  # noqa: S101  图片记录一定有文件
        data = await self._files.read(record.file_id)
        mime = record.file.mime if record.file is not None else "image/jpeg"
        reading = await self._images.read(data, mime, record_id=record.id)
        return Extraction(
            format_image_content(reading),
            ContentSource.OCR,
            {"image": {"imageType": reading.image_type}},
        )

    # -- 文件 -----------------------------------------------------------------

    async def _file(self, record: Record) -> Extraction:
        assert record.file_id is not None  # noqa: S101  文件记录一定有文件
        mime = record.file.mime if record.file is not None else "application/octet-stream"
        if mime == PDF_MIME:
            return await self._pdf(await self._files.read(record.file_id), record)
        if mime == DOCX_MIME or mime in TEXT_MIMES:
            parsed = await self._documents.parse(await self._files.read(record.file_id), mime)
            source = ContentSource.DOCX if parsed.format == "docx" else ContentSource.PLAIN
            return Extraction(parsed.text, source)
        return Extraction("", ContentSource.PLAIN, {}, [RecordWarning.EXTRACTION_UNSUPPORTED])

    async def _pdf(self, data: bytes, record: Record) -> Extraction:
        assert record.id is not None  # noqa: S101  已保存的记录
        parsed = await self._documents.parse(data, PDF_MIME)
        if parsed.encrypted:
            return Extraction("", ContentSource.PDF_TEXT, {}, [RecordWarning.PDF_ENCRYPTED])
        texts = {p.page: p.text.strip() for p in parsed.pages}
        scanned = [p.page for p in parsed.pages if _visible_chars(p.text) < SCANNED_PAGE_MIN_CHARS]
        to_ocr = scanned[: self._config.pdf_ocr_max_pages]
        skipped = set(scanned[self._config.pdf_ocr_max_pages :])
        if to_ocr:
            rendered = await self._documents.render_pages(data, to_ocr)
            limit = asyncio.Semaphore(self._config.vision_concurrency)
            record_id = record.id

            async def read(page: int, image: bytes) -> tuple[int, str]:
                async with limit:
                    reading = await self._images.read(
                        image, "image/jpeg", record_id=record_id, page_hint=page
                    )
                return page, reading.ocr_text.strip()

            for page, text in await asyncio.gather(
                *(read(page, image) for page, image in zip(to_ocr, rendered, strict=True))
            ):
                texts[page] = text
        parts: list[str] = []
        pages_meta: list[dict[str, object]] = []
        cursor = 0
        for page in sorted(texts):
            block = f"【第 {page} 页】\n{texts[page]}".rstrip()
            if parts:
                cursor += 2  # 页间空一行
            parts.append(block)
            entry: dict[str, object] = {
                "page": page,
                "charStart": cursor,
                "charEnd": cursor + len(block),
                "ocr": page in to_ocr,
            }
            if page in skipped:
                entry["skipped"] = True
            pages_meta.append(entry)
            cursor += len(block)
        warnings: list[str] = [RecordWarning.PDF_OCR_TRUNCATED] if skipped else []
        return Extraction(
            "\n\n".join(parts), ContentSource.PDF_TEXT, {"pages": pages_meta}, warnings
        )
