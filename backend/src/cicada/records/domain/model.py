"""记录的领域模型：``Record``（原文不可变、可追加补充内容）、处理状态机、检查点、警告、标签规范化。

业务规则都写在 ``Record`` 的方法里，用例只负责编排（详细设计 §2）。只依赖标准库。
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from .errors import (
    InvalidRecordError,
    RecordNotRetryableError,
    RecordStateError,
    ReminderSuggestionNotFoundError,
)
from .links import single_link

type RecordId = int
type FileId = int

MAX_TAG_CHARS = 12
MAX_USER_TAGS = 10
MAX_TITLE_CHARS = 200
FALLBACK_TITLE_CHARS = 20
MAX_SUPPLEMENT_CHARS = 20_000
SUPPLEMENT_META_KEY = "supplement"
"""``meta`` 里用户后来补充的内容（不改原文，只追加在附言后面并参与检索）。"""


class RecordKind(StrEnum):
    """记录类型。"""

    TEXT = "text"
    LINK = "link"
    AUDIO = "audio"
    IMAGE = "image"
    FILE = "file"
    INSIGHT = "insight"


class ProcessingStatus(StrEnum):
    """加工状态。"""

    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class RecordOrigin(StrEnum):
    """记录从哪里来。"""

    CAPTURE = "capture"
    """「记」页（含离线补传）。"""
    CHAT = "chat"
    """对话里 agent 的 save_record 工具。"""
    PHOTO_SYNC = "photo_sync"
    """iPhone 相册自动同步（iOS App）。「库」列表默认不显示，见 iOS 相册同步设计 §3.5。"""
    REFLECTION = "reflection"
    """定期反思（每日小结、周回顾等）生成的 insight 记录；不参与记忆抽取。"""


class ContentSource(StrEnum):
    """正文是怎么得到的。"""

    RAW = "raw"
    WEB = "web"
    ASR = "asr"
    OCR = "ocr"
    PDF_TEXT = "pdf_text"
    DOCX = "docx"
    PLAIN = "plain"


class Checkpoint(StrEnum):
    """流水线检查点（按顺序）。"""

    EXTRACTED = "extracted"
    ENRICHED = "enriched"
    REMINDERS_SCHEDULED = "reminders_scheduled"
    INDEXED = "indexed"


CHECKPOINT_ORDER: tuple[Checkpoint, ...] = tuple(Checkpoint)


class RecordWarning(StrEnum):
    """警告：记录已经可用，但某一步没有完全成功（详细设计 §2.4）。"""

    LINK_FETCH_FAILED = "link_fetch_failed"
    LINK_FETCH_BLOCKED = "link_fetch_blocked"
    SILENT_AUDIO = "silent_audio"
    PDF_ENCRYPTED = "pdf_encrypted"
    PDF_OCR_TRUNCATED = "pdf_ocr_truncated"
    CONTENT_TRUNCATED = "content_truncated"
    EXTRACTION_UNSUPPORTED = "extraction_unsupported"
    ENRICH_FAILED = "enrich_failed"
    EMBEDDING_FAILED = "embedding_failed"


_STAGE_WARNINGS: Mapping[Checkpoint, frozenset[str]] = {
    Checkpoint.EXTRACTED: frozenset(
        {
            RecordWarning.LINK_FETCH_FAILED,
            RecordWarning.LINK_FETCH_BLOCKED,
            RecordWarning.SILENT_AUDIO,
            RecordWarning.PDF_ENCRYPTED,
            RecordWarning.PDF_OCR_TRUNCATED,
            RecordWarning.CONTENT_TRUNCATED,
            RecordWarning.EXTRACTION_UNSUPPORTED,
        }
    ),
    Checkpoint.ENRICHED: frozenset({RecordWarning.ENRICH_FAILED}),
    Checkpoint.REMINDERS_SCHEDULED: frozenset(),
    Checkpoint.INDEXED: frozenset({RecordWarning.EMBEDDING_FAILED}),
}
"""每个阶段可能产生的警告：重做这个阶段时先清掉它们。"""

RETRYABLE_WARNINGS: Mapping[str, Checkpoint] = {
    RecordWarning.LINK_FETCH_FAILED: Checkpoint.EXTRACTED,
    RecordWarning.ENRICH_FAILED: Checkpoint.ENRICHED,
    RecordWarning.EMBEDDING_FAILED: Checkpoint.INDEXED,
}
"""可重试的警告 → 重试时从哪个阶段开始重做。"""


# ---------------------------------------------------------------------------
# 值对象
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordError:
    """最近一次失败的原因。"""

    code: str
    message: str


@dataclass(frozen=True)
class FileInfo:
    """记录引用的文件：给人看的文件名、真实类型、大小。"""

    name: str | None
    mime: str
    size: int


ALBUM_META_KEY = "album"
"""``meta`` 里记录所在相册的键（照片相册设计 §3）。"""


@dataclass(frozen=True)
class AlbumRef:
    """记录所在的相册（存在记录的 ``meta.album`` 里，用于检索标签和详情页）。"""

    id: int
    title: str
    summary: str = ""

    def to_meta(self) -> dict[str, object]:
        """写进 ``meta.album`` 的内容。"""
        return {"id": self.id, "title": self.title, "summary": self.summary}

    @classmethod
    def from_meta(cls, value: object) -> "AlbumRef | None":
        """从 ``meta.album`` 读出；格式不对时返回 None。"""
        if not isinstance(value, dict):
            return None
        album_id, title, summary = value.get("id"), value.get("title"), value.get("summary", "")
        if not isinstance(album_id, int) or not isinstance(title, str):
            return None
        return cls(album_id, title, summary if isinstance(summary, str) else "")


def search_labels(
    title: str | None, tags: Iterable[str], summary: str | None, album: AlbumRef | None
) -> str:
    """第 0 块的标签文本（A 权重分词）：标题、标签、摘要，以及所在相册的名字和摘要。"""
    parts = [title, *tags, summary]
    if album is not None:
        parts += [album.title, album.summary]
    return " ".join(p for p in parts if p)


@dataclass(frozen=True)
class ReminderIntent:
    """加工时识别出的提醒意图（已经过用例层校验）。"""

    title: str
    fire_at: datetime
    rrule: str | None
    note: str
    confidence: float
    evidence: str
    advance: tuple[str, ...] = ()
    """提前提醒（ISO 8601 时长，如 ``P30D``），原样交给 reminders；不参与指纹。"""

    def fingerprint(self) -> str:
        """``sha1(title|fire_at|rrule)``：重试时用它去重，避免重复建提醒。"""
        return reminder_fingerprint(self.title, self.fire_at, self.rrule)


def reminder_fingerprint(title: str, fire_at: datetime, rrule: str | None) -> str:
    """提醒意图的指纹（时间统一按 ISO 8601 的 UTC 表示）。"""
    moment = fire_at.timestamp()
    raw = f"{title.strip()}|{moment:.0f}|{rrule or ''}"
    return hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:16]


@dataclass(frozen=True)
class CreatedReminder:
    """由这条记录创建的提醒（自动创建或用户采纳建议）。"""

    reminder_id: int
    fingerprint: str
    title: str
    fire_at: datetime
    rrule: str | None
    auto: bool = True
    """True：加工时自动创建；False：用户采纳建议后创建。"""


@dataclass(frozen=True)
class ReminderSuggestion:
    """只作为建议的提醒意图（中等置信度、非手写内容、自动创建失败或超出数量）。"""

    fingerprint: str
    title: str
    fire_at: datetime
    rrule: str | None
    note: str
    confidence: float
    evidence: str
    reason: str | None = None
    accepted_reminder_id: int | None = None
    advance: tuple[str, ...] = ()

    @property
    def accepted(self) -> bool:
        """用户是否已经采纳。"""
        return self.accepted_reminder_id is not None

    @classmethod
    def from_intent(cls, intent: ReminderIntent, reason: str | None = None) -> "ReminderSuggestion":
        """把意图转成建议。"""
        return cls(
            fingerprint=intent.fingerprint(),
            title=intent.title,
            fire_at=intent.fire_at,
            rrule=intent.rrule,
            note=intent.note,
            confidence=intent.confidence,
            evidence=intent.evidence,
            reason=reason,
            advance=intent.advance,
        )

    def to_intent(self) -> ReminderIntent:
        """建议 → 意图（采纳时用来创建提醒）。"""
        return ReminderIntent(
            title=self.title,
            fire_at=self.fire_at,
            rrule=self.rrule,
            note=self.note,
            confidence=self.confidence,
            evidence=self.evidence,
            advance=self.advance,
        )


# ---------------------------------------------------------------------------
# 文本与标签
# ---------------------------------------------------------------------------

_MANY_NEWLINES = re.compile(r"\n{3,}")
_SPACES = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """统一换行为 ``\\n``、去掉每行行尾空白、连续 3 个以上换行压成 2 个、去掉首尾空白。"""
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in unified.split("\n")]
    return _MANY_NEWLINES.sub("\n\n", "\n".join(lines)).strip()


def normalize_tag(tag: str) -> str | None:
    """NFKC → 去首尾空白和开头的 ``#`` → 英文转小写 → 中间连续空白合并；超过 12 字或为空返回 None。"""
    value = unicodedata.normalize("NFKC", tag).strip().lstrip("#").strip()
    value = _SPACES.sub(" ", value.lower())
    if not value or len(value) > MAX_TAG_CHARS:
        return None
    return value


def normalize_tags(tags: Iterable[str], *, limit: int | None = None) -> list[str]:
    """规范化、丢掉不合格的、去重（保持顺序）；给了 limit 时只保留前几个。"""
    result: list[str] = []
    for tag in tags:
        normalized = normalize_tag(tag)
        if normalized is not None and normalized not in result:
            result.append(normalized)
    return result if limit is None else result[:limit]


def reuse_vocabulary(tags: Iterable[str], vocabulary: Iterable[str]) -> list[str]:
    """模型给的标签与已有标签规范化后相同时，改用已有的写法。"""
    known: dict[str, str] = {}
    for existing in vocabulary:
        normalized = normalize_tag(existing)
        if normalized is not None:
            known.setdefault(normalized, existing)
    return [known.get(tag, tag) for tag in tags]


def kind_for_mime(mime: str) -> RecordKind:
    """按真实类型决定文件记录的类型（详细设计 §6.5）。"""
    if mime in ("image/jpeg", "image/png", "image/apng", "image/webp", "image/gif", "image/heic"):
        return RecordKind.IMAGE
    if mime.startswith("audio/") or mime in ("video/webm", "video/mp4"):
        return RecordKind.AUDIO
    return RecordKind.FILE


def format_duration(duration_ms: int) -> str:
    """毫秒 → ``mm:ss``。"""
    seconds = max(duration_ms, 0) // 1000
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


# ---------------------------------------------------------------------------
# Record
# ---------------------------------------------------------------------------


def _require_aware(value: datetime, name: str) -> datetime:
    if value.utcoffset() is None:
        raise InvalidRecordError(f"{name} 必须带时区")
    return value


@dataclass
class Record:
    """一条记录。原文、类型、URL、文件、记下的时间没有任何修改方法，从模型层面保证不可变。"""

    id: RecordId | None
    kind: RecordKind
    origin: RecordOrigin
    raw_text: str
    source_url: str | None
    file_id: FileId | None
    captured_at: datetime
    file: FileInfo | None = None
    taken_at: datetime | None = None
    """拍摄时间（照片 EXIF）；和记下时间一样不可改，只在为空时由整理任务从原文件补上。"""
    status: ProcessingStatus = ProcessingStatus.PENDING
    content: str | None = None
    content_source: ContentSource | None = None
    title: str | None = None
    summary: str | None = None
    tags: list[str] = field(default_factory=list)
    title_by_user: bool = False
    tags_by_user: bool = False
    error: RecordError | None = None
    warnings: list[str] = field(default_factory=list)
    checkpoints: set[Checkpoint] = field(default_factory=set)
    process_attempts: int = 0
    meta: dict[str, object] = field(default_factory=dict)
    reminders_created: list[CreatedReminder] = field(default_factory=list)
    reminder_suggestions: list[ReminderSuggestion] = field(default_factory=list)
    pending_reminders: list[ReminderIntent] = field(default_factory=list)
    """高置信度、等待在阶段 5 创建的提醒意图（崩溃恢复时还在）。"""
    idempotency_key: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    processed_at: datetime | None = None
    deleted_at: datetime | None = None

    # -- 工厂 -----------------------------------------------------------------

    @classmethod
    def capture_text(
        cls,
        text: str,
        *,
        captured_at: datetime,
        origin: RecordOrigin = RecordOrigin.CAPTURE,
        idempotency_key: str | None = None,
        tags: Sequence[str] | None = None,
    ) -> "Record":
        """文字记录：恰好一个 URL 时是链接记录，否则是文字记录。

        Raises:
            InvalidRecordError: 文字为空、时间没带时区、标签太多。
        """
        if not text.strip():
            raise InvalidRecordError("内容不能为空")
        link = single_link(text)
        record = cls(
            id=None,
            kind=RecordKind.LINK if link is not None else RecordKind.TEXT,
            origin=origin,
            raw_text=text,
            source_url=link.url if link is not None else None,
            file_id=None,
            captured_at=_require_aware(captured_at, "capturedAt"),
            idempotency_key=idempotency_key,
        )
        if tags:
            record.edit(tags=list(tags))
        return record

    @classmethod
    def capture_file(
        cls,
        file_id: FileId,
        file: FileInfo,
        *,
        caption: str,
        captured_at: datetime,
        origin: RecordOrigin = RecordOrigin.CAPTURE,
        idempotency_key: str | None = None,
        duplicate_of: RecordId | None = None,
        taken_at: datetime | None = None,
    ) -> "Record":
        """文件记录：按真实类型决定是语音、图片还是文件；拍摄时间只对图片有意义。"""
        kind = kind_for_mime(file.mime)
        record = cls(
            id=None,
            kind=kind,
            origin=origin,
            raw_text=caption.strip(),
            source_url=None,
            file_id=file_id,
            captured_at=_require_aware(captured_at, "capturedAt"),
            file=file,
            taken_at=_require_aware(taken_at, "takenAt")
            if taken_at is not None and kind is RecordKind.IMAGE
            else None,
            idempotency_key=idempotency_key,
        )
        if duplicate_of is not None:
            record.meta["duplicate_of"] = duplicate_of
        return record

    @classmethod
    def capture_insight(
        cls,
        title: str,
        body_md: str,
        *,
        captured_at: datetime,
        tags: Sequence[str] | None = None,
    ) -> "Record":
        """反思 / 小结生成的 insight 记录：直接为 ready 状态，不触发记忆抽取。"""
        body = body_md.strip()
        if not body:
            raise InvalidRecordError("反思内容不能为空")
        aware = _require_aware(captured_at, "capturedAt")
        clean_title = " ".join(title.split())[:MAX_TITLE_CHARS] or "每日小结"
        return cls(
            id=None,
            kind=RecordKind.INSIGHT,
            origin=RecordOrigin.REFLECTION,
            raw_text=body,
            source_url=None,
            file_id=None,
            content=body,
            content_source=ContentSource.RAW,
            title=clean_title,
            summary="",
            tags=normalize_tags(tags or ("回顾",)),
            status=ProcessingStatus.READY,
            captured_at=aware,
            processed_at=aware,
        )

    # -- 查询 -----------------------------------------------------------------

    @property
    def is_deleted(self) -> bool:
        """是否已软删除。"""
        return self.deleted_at is not None

    @property
    def retryable(self) -> bool:
        """当前能否由用户发起重试。"""
        if self.status is ProcessingStatus.FAILED:
            return True
        return self.status is ProcessingStatus.READY and any(
            w in RETRYABLE_WARNINGS for w in self.warnings
        )

    def note(self) -> str:
        """附言：链接类是原文去掉 URL，文件类是附言，文字类没有再附上后来补充的内容。"""
        if self.kind is RecordKind.TEXT:
            base = ""
        elif self.kind is RecordKind.LINK:
            match = single_link(self.raw_text)
            base = match.note if match is not None else ""
        else:
            base = self.raw_text.strip()
        supplement = self.supplement()
        if not supplement:
            return base
        return f"{base}\n\n{supplement}" if base else supplement

    def supplement(self) -> str:
        """用户后来补充的内容（没有时为空串）；原文、正文和来源都不受影响。"""
        value = self.meta.get(SUPPLEMENT_META_KEY)
        return value if isinstance(value, str) else ""

    def indexable_text(self) -> str:
        """可检索文本：附言在前、正文在后，中间空一行；都为空时退回文件名。已规范化换行。"""
        if self.kind is RecordKind.TEXT:
            parts = [self.content if self.content is not None else self.raw_text, self.supplement()]
        else:
            parts = [self.note(), self.content or ""]
        text = normalize_text("\n\n".join(p for p in parts if p and p.strip()))
        if not text and self.file is not None and self.file.name:
            return self.file.name
        return text

    def fallback_title(self) -> str:
        """加工失败或没有内容时的兜底标题。"""
        first_line = next((line.strip() for line in self.indexable_text().split("\n")), "")
        if first_line and not (self.file is not None and first_line == self.file.name):
            return first_line[:FALLBACK_TITLE_CHARS]
        if self.kind is RecordKind.AUDIO:
            duration = self.meta.get("asr")
            millis = duration.get("durationMs", 0) if isinstance(duration, dict) else 0
            return f"语音记录 {format_duration(millis if isinstance(millis, int) else 0)}"
        if self.kind is RecordKind.IMAGE:
            return "图片"
        if self.file is not None and self.file.name:
            return self.file.name[:MAX_TITLE_CHARS]
        if self.source_url:
            return self.source_url[:MAX_TITLE_CHARS]
        return "记录"

    @property
    def album(self) -> AlbumRef | None:
        """所在相册（来自 ``meta.album``）。"""
        return AlbumRef.from_meta(self.meta.get(ALBUM_META_KEY))

    def search_labels(self) -> str:
        """第 0 块的标签文本：标题、标签、摘要和所在相册（见 ``search_labels``）。"""
        return search_labels(self.title, self.tags, self.summary, self.album)

    def known_reminder_ids(self) -> list[int]:
        """由这条记录创建的全部提醒 ID（自动创建的和采纳建议创建的）。"""
        ids = [r.reminder_id for r in self.reminders_created]
        ids += [
            s.accepted_reminder_id
            for s in self.reminder_suggestions
            if s.accepted_reminder_id is not None and s.accepted_reminder_id not in ids
        ]
        return ids

    def find_suggestion(self, suggestion_id: str) -> ReminderSuggestion:
        """按 ID（指纹）找提醒建议。

        Raises:
            ReminderSuggestionNotFoundError: 没有这条建议。
        """
        for suggestion in self.reminder_suggestions:
            if suggestion.fingerprint == suggestion_id:
                return suggestion
        raise ReminderSuggestionNotFoundError(suggestion_id)

    # -- 状态机 ---------------------------------------------------------------

    def start_processing(self) -> None:
        """worker 认领：只允许 ``pending → processing``，尝试次数加一。"""
        if self.status is not ProcessingStatus.PENDING:
            raise RecordStateError(f"记录状态 {self.status} 不能开始处理")
        self.status = ProcessingStatus.PROCESSING
        self.process_attempts += 1

    def resume_processing(self) -> None:
        """崩溃恢复：``processing → processing``（也接受 ``pending``），从检查点继续。"""
        if self.status is ProcessingStatus.PENDING:
            self.start_processing()
            return
        if self.status is not ProcessingStatus.PROCESSING:
            raise RecordStateError(f"记录状态 {self.status} 不能继续处理")
        self.process_attempts += 1

    def _require_processing(self) -> None:
        if self.status is not ProcessingStatus.PROCESSING:
            raise RecordStateError(f"记录状态 {self.status} 不在处理中")

    def _replace_stage_warnings(self, stage: Checkpoint, warnings: Iterable[str]) -> None:
        stale = _STAGE_WARNINGS[stage]
        kept = [w for w in self.warnings if w not in stale]
        for warning in warnings:
            if warning not in kept:
                kept.append(warning)
        self.warnings = kept

    def mark_extracted(
        self,
        content: str,
        source: ContentSource,
        *,
        meta_patch: Mapping[str, object] | None = None,
        warnings: Sequence[str] = (),
        max_chars: int | None = None,
    ) -> None:
        """写正文（超过上限时截断并加 ``content_truncated``），加检查点 ``extracted``。"""
        self._require_processing()
        found = list(warnings)
        if max_chars is not None and len(content) > max_chars:
            content = content[:max_chars]
            found.append(RecordWarning.CONTENT_TRUNCATED)
        self.content = content
        self.content_source = source
        self.meta.update(meta_patch or {})
        self._replace_stage_warnings(Checkpoint.EXTRACTED, found)
        self.checkpoints.add(Checkpoint.EXTRACTED)

    def apply_enrichment(
        self,
        *,
        title: str,
        summary: str,
        tags: Sequence[str],
        warnings: Sequence[str] = (),
        pending_reminders: Sequence[ReminderIntent] = (),
        suggestions: Sequence[ReminderSuggestion] = (),
    ) -> None:
        """写标题、摘要、标签；用户改过的标题、标签不覆盖。加检查点 ``enriched``。

        未采纳的旧建议被新的替换；已采纳的保留。
        """
        self._require_processing()
        if not self.title_by_user:
            self.title = title[:MAX_TITLE_CHARS]
        self.summary = summary or None
        if not self.tags_by_user:
            self.tags = list(tags)
        self._replace_stage_warnings(Checkpoint.ENRICHED, warnings)
        self.pending_reminders = list(pending_reminders)
        accepted = [s for s in self.reminder_suggestions if s.accepted]
        self.reminder_suggestions = accepted
        self._add_suggestions(suggestions)
        self.checkpoints.add(Checkpoint.ENRICHED)

    def _add_suggestions(self, suggestions: Iterable[ReminderSuggestion]) -> None:
        taken = {s.fingerprint for s in self.reminder_suggestions}
        taken |= {r.fingerprint for r in self.reminders_created}
        for suggestion in suggestions:
            if suggestion.fingerprint not in taken:
                self.reminder_suggestions.append(suggestion)
                taken.add(suggestion.fingerprint)

    def add_created_reminder(self, reminder: CreatedReminder) -> None:
        """记下一个自动创建的提醒（每创建一个就提交一次，崩溃重试时按指纹跳过）。"""
        if all(r.fingerprint != reminder.fingerprint for r in self.reminders_created):
            self.reminders_created.append(reminder)

    def record_reminders(
        self,
        created: Sequence[CreatedReminder] = (),
        downgraded: Sequence[ReminderSuggestion] = (),
    ) -> None:
        """记下阶段 5 自动创建的提醒和降级为建议的意图，加检查点 ``reminders_scheduled``。"""
        self._require_processing()
        for reminder in created:
            self.add_created_reminder(reminder)
        self._add_suggestions(downgraded)
        self.pending_reminders = []
        self.checkpoints.add(Checkpoint.REMINDERS_SCHEDULED)

    def mark_ready(self, now: datetime, *, warnings: Sequence[str] = ()) -> None:
        """``processing → ready``：清空错误，写完成时间，加检查点 ``indexed``。"""
        self._require_processing()
        self._replace_stage_warnings(Checkpoint.INDEXED, warnings)
        self.status = ProcessingStatus.READY
        self.error = None
        self.processed_at = now
        self.checkpoints.add(Checkpoint.INDEXED)

    def mark_retryable_failure(self, error: RecordError) -> None:
        """``processing → pending``：记下错误，等任务队列退避重试。"""
        self._require_processing()
        self.status = ProcessingStatus.PENDING
        self.error = error

    def mark_failed(self, error: RecordError) -> None:
        """``processing``（或 ``pending``）→ ``failed``：永久错误，或最后一次尝试也失败。"""
        if self.status not in (ProcessingStatus.PROCESSING, ProcessingStatus.PENDING):
            raise RecordStateError(f"记录状态 {self.status} 不能标为失败")
        self.status = ProcessingStatus.FAILED
        self.error = error

    def request_retry(self) -> None:
        """用户重试：``failed`` 保留检查点；``ready`` 带可重试警告时从对应阶段重做。

        Raises:
            RecordNotRetryableError: 当前状态不能重试。
        """
        if self.status is ProcessingStatus.FAILED:
            pass
        elif self.status is ProcessingStatus.READY:
            stages = [RETRYABLE_WARNINGS[w] for w in self.warnings if w in RETRYABLE_WARNINGS]
            if not stages:
                raise RecordNotRetryableError("记录已处理完成，没有需要重试的步骤")
            first = min(CHECKPOINT_ORDER.index(stage) for stage in stages)
            for stage in CHECKPOINT_ORDER[first:]:
                self.checkpoints.discard(stage)
                self._replace_stage_warnings(stage, ())
        else:
            raise RecordNotRetryableError("记录正在处理中，不能重试")
        self.status = ProcessingStatus.PENDING
        self.error = None
        self.process_attempts = 0

    def request_reindex(self) -> None:
        """用户补充内容后只重建检索索引：保留提取、加工、提醒检查点，回到 ``pending``。

        Raises:
            InvalidRecordError: 记录还没处理完成，不能补内容。
        """
        if self.status is not ProcessingStatus.READY:
            raise InvalidRecordError("记录处理完成后才能补充内容")
        self.status = ProcessingStatus.PENDING
        self.error = None
        self.process_attempts = 0
        self.checkpoints.discard(Checkpoint.INDEXED)

    # -- 用户操作 -------------------------------------------------------------

    def edit(self, *, title: str | None = None, tags: Sequence[str] | None = None) -> list[str]:
        """用户改标题和 / 或标签；改过的字段以后重新加工也不会被覆盖。返回改动的字段名。

        Raises:
            InvalidRecordError: 标题为空或超长、标签超过 10 个。
        """
        changed: list[str] = []
        if title is not None:
            cleaned = " ".join(title.split())
            if not cleaned:
                raise InvalidRecordError("标题不能为空")
            if len(cleaned) > MAX_TITLE_CHARS:
                raise InvalidRecordError(f"标题不能超过 {MAX_TITLE_CHARS} 字")
            self.title = cleaned
            self.title_by_user = True
            changed.append("title")
        if tags is not None:
            normalized = normalize_tags(tags)
            if len(normalized) > MAX_USER_TAGS:
                raise InvalidRecordError(f"标签最多 {MAX_USER_TAGS} 个")
            self.tags = normalized
            self.tags_by_user = True
            changed.append("tags")
        return changed

    def append_supplement(self, text: str) -> None:
        """在已有记录的附言后追加一段补充内容；原文、类型、URL、文件和记下时间都不变。

        Raises:
            InvalidRecordError: 补充内容为空或超过上限。
        """
        cleaned = normalize_text(text)
        if not cleaned:
            raise InvalidRecordError("补充内容不能为空")
        existing = self.supplement()
        combined = f"{existing}\n\n{cleaned}" if existing else cleaned
        if len(combined) > MAX_SUPPLEMENT_CHARS:
            raise InvalidRecordError(f"补充内容不能超过 {MAX_SUPPLEMENT_CHARS} 字")
        self.meta[SUPPLEMENT_META_KEY] = combined

    def fill_taken_at(self, taken_at: datetime) -> bool:
        """整理照片时从原文件 EXIF 补上拍摄时间：只对图片、只在为空时生效。返回是否改了。

        Raises:
            InvalidRecordError: 时间没带时区。
        """
        if self.kind is not RecordKind.IMAGE or self.taken_at is not None:
            return False
        self.taken_at = _require_aware(taken_at, "takenAt")
        return True

    def assign_album(self, album: AlbumRef | None) -> bool:
        """更新所在相册（None 表示不在任何相册里）。返回是否有变化（调用方据此重算标签分词）。"""
        if album == self.album:
            return False
        if album is None:
            self.meta.pop(ALBUM_META_KEY, None)
        else:
            self.meta[ALBUM_META_KEY] = album.to_meta()
        return True

    def accept_suggestion(self, suggestion_id: str, reminder_id: int) -> None:
        """用户采纳了一条提醒建议，记下创建出的提醒 ID。"""
        suggestion = self.find_suggestion(suggestion_id)
        index = self.reminder_suggestions.index(suggestion)
        self.reminder_suggestions[index] = ReminderSuggestion(
            fingerprint=suggestion.fingerprint,
            title=suggestion.title,
            fire_at=suggestion.fire_at,
            rrule=suggestion.rrule,
            note=suggestion.note,
            confidence=suggestion.confidence,
            evidence=suggestion.evidence,
            reason=suggestion.reason,
            accepted_reminder_id=reminder_id,
        )

    def delete(self, now: datetime) -> None:
        """软删除；已删除的再删不报错（保留第一次的时间）。"""
        if self.deleted_at is None:
            self.deleted_at = now
