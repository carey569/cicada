"""用例返回给调用方（路由、导出）的结果对象，以及领域对象 → 结果对象的转换。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from ..domain.model import (
    AlbumRef,
    ProcessingStatus,
    Record,
    RecordError,
    RecordKind,
    RecordOrigin,
    ReminderSuggestion,
)
from .ports import LinkedReminder, ReminderLookup


@dataclass(frozen=True)
class FileView:
    """记录引用的文件。"""

    name: str | None
    mime: str
    size: int


@dataclass(frozen=True)
class ReminderLinkView:
    """由记录创建的提醒（自动创建或采纳建议创建）及其当前状态。

    Attributes:
        status: 来自 reminders 的当前状态；reminders 不可用时为 None。
        auto: True 为加工时自动创建，False 为用户采纳建议创建。
    """

    reminder_id: int
    title: str
    status: str | None
    fire_at: datetime
    next_fire_at: datetime | None
    rrule: str | None
    auto: bool


@dataclass(frozen=True)
class ReminderSuggestionView:
    """一条提醒建议；``accepted`` 时 ``reminder_id`` 是采纳后创建的提醒。"""

    suggestion_id: str
    title: str
    fire_at: datetime
    rrule: str | None
    next_fire_at: datetime | None
    """采纳后第一次提醒的时间（按规则算，农历日期不用模型换算的）；单次提醒同 ``fire_at``；
    已采纳或算不出时为 None。"""
    note: str
    confidence: float
    evidence: str
    reason: str | None
    accepted: bool
    reminder_id: int | None


@dataclass(frozen=True)
class RecordView:
    """记录（列表、详情、创建共用；不含正文）。"""

    id: int
    kind: RecordKind
    origin: RecordOrigin
    raw_text: str
    note: str
    source_url: str | None
    file: FileView | None
    has_file: bool
    title: str | None
    summary: str | None
    tags: list[str]
    status: ProcessingStatus
    warnings: list[str]
    error: RecordError | None
    retryable: bool
    reminders: list[ReminderLinkView]
    reminder_suggestions: list[ReminderSuggestionView]
    captured_at: datetime
    created_at: datetime | None
    processed_at: datetime | None
    taken_at: datetime | None = None
    """拍摄时间（照片 EXIF）。"""
    album: AlbumRef | None = None
    """所在相册。"""


@dataclass(frozen=True)
class RecordDetail:
    """记录详情：记录 + 一段正文 + 按类型的附加信息。"""

    record: RecordView
    content: str
    content_offset: int
    content_total_chars: int
    content_next_offset: int | None
    extras: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class CaptureResult:
    """创建结果；``replayed`` 为 True 表示幂等重放（返回的是已有记录）。"""

    record: RecordView
    replayed: bool = False


@dataclass(frozen=True)
class RecordListResult:
    """时间线 / 库列表的一页。"""

    items: list[RecordView]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True)
class SearchMatch:
    """搜索命中：片段、高亮区间（码点偏移，相对片段）、融合分数。"""

    snippet: str
    highlights: list[tuple[int, int]]
    score: float


@dataclass(frozen=True)
class SearchHit:
    """一条搜索结果。"""

    record: RecordView
    match: SearchMatch


@dataclass(frozen=True)
class SearchResult:
    """搜索结果的一页；``degraded`` 里有 ``vector`` 表示语义检索暂不可用、只按关键词搜。"""

    items: list[SearchHit]
    total: int
    page: int
    page_size: int
    degraded: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DeleteResult:
    """删除结果：取消了几个还没触发的提醒、保留了几个。"""

    reminders_cancelled: int
    reminders_kept: int


_EXTRA_KEYS: Mapping[str, str] = {"asr": "audio", "web": "web", "pages": "pages", "image": "image"}


def record_extras(record: Record) -> dict[str, object]:
    """``meta`` 里和类型相关、给前端看的部分（``extras``）。"""
    extras: dict[str, object] = {}
    for meta_key, extra_key in _EXTRA_KEYS.items():
        value = record.meta.get(meta_key)
        if value is not None:
            extras[extra_key] = value
    return extras


def _file_view(record: Record) -> FileView | None:
    if record.file is not None:
        return FileView(record.file.name, record.file.mime, record.file.size)
    web = record.meta.get("web")
    if isinstance(web, dict) and isinstance(web.get("file"), dict):
        info = web["file"]
        return FileView(
            name=info.get("name") if isinstance(info.get("name"), str) else None,
            mime=str(info.get("mime", "application/octet-stream")),
            size=int(info.get("size", 0)),
        )
    return None


def _reminder_links(
    record: Record, linked: Sequence[LinkedReminder] | None
) -> list[ReminderLinkView]:
    live = {r.reminder_id: r for r in linked or ()}
    snapshots: list[tuple[int, str, datetime, str | None, bool]] = [
        (r.reminder_id, r.title, r.fire_at, r.rrule, r.auto) for r in record.reminders_created
    ]
    snapshots += [
        (s.accepted_reminder_id, s.title, s.fire_at, s.rrule, False)
        for s in record.reminder_suggestions
        if s.accepted_reminder_id is not None
    ]
    views: list[ReminderLinkView] = []
    seen: set[int] = set()
    for reminder_id, title, fire_at, rrule, auto in snapshots:
        if reminder_id in seen:
            continue
        seen.add(reminder_id)
        current = live.get(reminder_id)
        views.append(
            ReminderLinkView(
                reminder_id=reminder_id,
                title=current.title if current else title,
                status=current.status if current else None,
                fire_at=current.fire_at if current else fire_at,
                next_fire_at=current.next_fire_at if current else None,
                rrule=current.rrule if current else rrule,
                auto=auto,
            )
        )
    for current in linked or ():
        if current.reminder_id not in seen:
            seen.add(current.reminder_id)
            views.append(
                ReminderLinkView(
                    reminder_id=current.reminder_id,
                    title=current.title,
                    status=current.status,
                    fire_at=current.fire_at,
                    next_fire_at=current.next_fire_at,
                    rrule=current.rrule,
                    auto=False,
                )
            )
    return views


def _suggestion_view(
    suggestion: ReminderSuggestion, first_fire_times: Mapping[str, datetime]
) -> ReminderSuggestionView:
    next_fire_at: datetime | None = None
    if not suggestion.accepted:
        next_fire_at = (
            suggestion.fire_at
            if suggestion.rrule is None
            else first_fire_times.get(suggestion.fingerprint)
        )
    return ReminderSuggestionView(
        suggestion_id=suggestion.fingerprint,
        title=suggestion.title,
        fire_at=suggestion.fire_at,
        rrule=suggestion.rrule,
        next_fire_at=next_fire_at,
        note=suggestion.note,
        confidence=suggestion.confidence,
        evidence=suggestion.evidence,
        reason=suggestion.reason,
        accepted=suggestion.accepted,
        reminder_id=suggestion.accepted_reminder_id,
    )


def to_record_view(
    record: Record,
    linked: Sequence[LinkedReminder] | None = None,
    first_fire_times: Mapping[str, datetime] | None = None,
) -> RecordView:
    """领域对象 → 结果对象。

    Args:
        record: 记录。
        linked: reminders 里查到的这条记录的提醒（用于带上当前状态）。
        first_fire_times: 重复提醒建议（按指纹）采纳后第一次提醒的时间。
    """
    if record.id is None:  # pragma: no cover  保存后才会转换
        raise ValueError("记录还没有 ID")
    file_view = _file_view(record)
    return RecordView(
        id=record.id,
        kind=record.kind,
        origin=record.origin,
        raw_text=record.raw_text,
        note=record.note(),
        source_url=record.source_url,
        file=file_view,
        has_file=file_view is not None,
        title=record.title,
        summary=record.summary,
        tags=list(record.tags),
        status=record.status,
        warnings=list(record.warnings),
        error=record.error,
        retryable=record.retryable,
        reminders=_reminder_links(record, linked),
        reminder_suggestions=[
            _suggestion_view(s, first_fire_times or {}) for s in record.reminder_suggestions
        ],
        captured_at=record.captured_at,
        created_at=record.created_at,
        processed_at=record.processed_at,
        taken_at=record.taken_at,
        album=record.album,
    )


async def linked_reminders(
    lookup: ReminderLookup, records: Sequence[Record]
) -> dict[int, list[LinkedReminder]]:
    """只为确实创建过提醒的记录去 reminders 查当前状态（避免每条记录都查一次）。"""
    ids = [r.id for r in records if r.id is not None and r.known_reminder_ids()]
    if not ids:
        return {}
    return await lookup.for_records(ids)


async def suggestion_fire_times(
    lookup: ReminderLookup, records: Sequence[Record]
) -> dict[str, datetime]:
    """还没采纳的重复提醒建议（按指纹）采纳后第一次提醒的时间；单次提醒就是 ``fire_at``，不用算。"""
    pending = [
        s for r in records for s in r.reminder_suggestions if not s.accepted and s.rrule is not None
    ]
    if not pending:
        return {}
    times = await lookup.first_fire_times([s.to_intent() for s in pending])
    return {s.fingerprint: when for s, when in zip(pending, times, strict=True) if when is not None}


async def to_record_views(lookup: ReminderLookup, records: Sequence[Record]) -> list[RecordView]:
    """批量转换，并带上提醒的当前状态和提醒建议的第一次提醒时间。"""
    linked = await linked_reminders(lookup, records)
    first_fire_times = await suggestion_fire_times(lookup, records)
    return [to_record_view(r, linked.get(r.id or 0), first_fire_times) for r in records]
