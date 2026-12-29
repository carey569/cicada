"""``RecordSearch`` / ``RecordWriter`` 的实现：调用 records 模块导出的 ``agent.*``（契约见共用约定第 5 节
和 records 的导出契约）。

records 导出（都是 async 可调用对象，结果是 ``cicada.records.app.agent_views`` 里的 frozen dataclass）：

- ``agent.search(query, *, kinds=None, since=None, until=None, limit=8) -> list[RecordHitView]``
- ``agent.read(record_id, *, offset=0, max_chars=4000) -> RecordContentView``；不存在抛 ``RecordNotFoundError``
- ``agent.capture_text(text, *, tags=None, origin="chat") -> RecordRefView``
- ``agent.update_record(record_id, *, append_note=None, title=None, tags=None) -> RecordRefView``

``RecordHitView`` / ``RecordContentView`` 的 ``reminders`` 是由这条记录创建的提醒（``RecordReminderView``）；
没有这个字段的旧版导出按「没有提醒」处理。

这里按结构（Protocol）使用这些结果，不 import records 的类型：records 模块缺席时（只装了部分模块的测试、
records 还没接入），assistant 照样能构建，工具调用时返回 ``RECORDS_UNAVAILABLE`` 错误结果。
导出在调用时才查找，所以对模块构建顺序没有要求。
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, cast

from cicada.assistant.app.kernel.tools import ToolDomainError
from cicada.assistant.app.ports import (
    RecordContent,
    RecordHit,
    RecordNotFound,
    RecordRef,
    RecordReminder,
)
from cicada.platform.modules import ExportRegistry

MODULE = "records"
SEARCH = "agent.search"
READ = "agent.read"
CAPTURE = "agent.capture_text"
UPDATE = "agent.update_record"
NOT_FOUND_ERROR = "RecordNotFoundError"
"""records 的 ``cicada.records.domain.errors.RecordNotFoundError``（按类名识别）。"""
INVALID_RECORD_ERROR = "InvalidRecordError"
"""records 的 ``InvalidRecordError``（按类名识别）。"""


class _ReminderView(Protocol):
    @property
    def reminder_id(self) -> int: ...
    @property
    def title(self) -> str: ...
    @property
    def status(self) -> str | None: ...
    @property
    def fire_at(self) -> datetime: ...
    @property
    def next_fire_at(self) -> datetime | None: ...
    @property
    def rrule(self) -> str | None: ...
    @property
    def auto(self) -> bool: ...


class _HitView(Protocol):
    @property
    def record_id(self) -> int: ...
    @property
    def kind(self) -> str: ...
    @property
    def title(self) -> str | None: ...
    @property
    def snippet(self) -> str: ...
    @property
    def created_at(self) -> datetime: ...
    @property
    def score(self) -> float: ...


class _ContentView(Protocol):
    @property
    def record_id(self) -> int: ...
    @property
    def kind(self) -> str: ...
    @property
    def title(self) -> str | None: ...
    @property
    def text(self) -> str: ...
    @property
    def offset(self) -> int: ...
    @property
    def next_offset(self) -> int | None: ...
    @property
    def total_chars(self) -> int: ...
    @property
    def created_at(self) -> datetime: ...
    @property
    def source_url(self) -> str | None: ...


class _RefView(Protocol):
    @property
    def record_id(self) -> int: ...
    @property
    def kind(self) -> str: ...
    @property
    def title(self) -> str | None: ...


class _SearchFn(Protocol):
    async def __call__(
        self,
        query: str,
        *,
        kinds: Sequence[str] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 8,
    ) -> Sequence[_HitView]: ...


class _ReadFn(Protocol):
    async def __call__(
        self, record_id: int, *, offset: int = 0, max_chars: int = 4000
    ) -> _ContentView: ...


class _CaptureFn(Protocol):
    async def __call__(
        self, text: str, *, tags: Sequence[str] | None = None, origin: str = "chat"
    ) -> _RefView: ...


class _UpdateFn(Protocol):
    async def __call__(
        self,
        record_id: int,
        *,
        append_note: str | None = None,
        title: str | None = None,
        tags: Sequence[str] | None = None,
    ) -> _RefView: ...


def _reminders(view: object) -> tuple[RecordReminder, ...]:
    """记录导出结果里的 ``reminders``（由这条记录创建的提醒）；没有这个字段时为空。"""
    items = cast(Sequence[_ReminderView], getattr(view, "reminders", ()))
    return tuple(
        RecordReminder(
            reminder_id=str(r.reminder_id),
            title=r.title,
            status=r.status,
            fire_at=r.fire_at,
            next_fire_at=r.next_fire_at,
            rrule=r.rrule,
            auto=r.auto,
        )
        for r in items
    )


def is_record_not_found(err: BaseException) -> bool:
    """是不是 records 的 ``RecordNotFoundError``（含子类）。"""
    return any(cls.__name__ == NOT_FOUND_ERROR for cls in type(err).__mro__)


def is_invalid_record(err: BaseException) -> bool:
    """是不是 records 的 ``InvalidRecordError``（含子类）。"""
    return any(cls.__name__ == INVALID_RECORD_ERROR for cls in type(err).__mro__)


class RecordsAdapter:
    """``RecordSearch`` + ``RecordWriter``。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    def _export(self, name: str) -> object:
        value = self._exports.get(MODULE, name)
        if value is None or not callable(value):
            raise ToolDomainError("RECORDS_UNAVAILABLE", "记录功能暂时不可用")
        return value

    async def search(
        self,
        query: str,
        kinds: Sequence[str] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 8,
    ) -> list[RecordHit]:
        """混合检索。"""
        search = cast(_SearchFn, self._export(SEARCH))
        hits = await search(query, kinds=kinds, since=since, until=until, limit=limit)
        return [
            RecordHit(
                record_id=str(h.record_id),
                kind=h.kind,
                title=h.title,
                snippet=h.snippet,
                created_at=h.created_at,
                score=h.score,
                reminders=_reminders(h),
            )
            for h in hits
        ]

    async def get(self, record_id: str, offset: int = 0, max_chars: int = 6000) -> RecordContent:
        """读正文片段。

        Raises:
            RecordNotFound: 记录不存在或已删除。
        """
        read = cast(_ReadFn, self._export(READ))
        try:
            view = await read(int(record_id), offset=offset, max_chars=max_chars)
        except Exception as err:
            if is_record_not_found(err):
                raise RecordNotFound(record_id) from err
            raise
        return RecordContent(
            record_id=str(view.record_id),
            kind=view.kind,
            title=view.title,
            text=view.text,
            offset=view.offset,
            next_offset=view.next_offset,
            total_chars=view.total_chars,
            created_at=view.created_at,
            source_url=view.source_url,
            reminders=_reminders(view),
            note=getattr(view, "note", ""),
        )

    async def save_text(self, text: str, tags: Sequence[str] | None = None) -> RecordRef:
        """保存为一条文字记录（``origin = 'chat'``）。"""
        capture = cast(_CaptureFn, self._export(CAPTURE))
        ref = await capture(text, tags=tags, origin="chat")
        return RecordRef(record_id=str(ref.record_id), kind=ref.kind, title=ref.title)

    async def update(
        self,
        record_id: str,
        *,
        append_note: str | None = None,
        title: str | None = None,
        tags: Sequence[str] | None = None,
    ) -> RecordRef:
        """修改已有记录；记录不存在或参数不合法时转换成工具错误。"""
        update = cast(_UpdateFn, self._export(UPDATE))
        try:
            ref = await update(int(record_id), append_note=append_note, title=title, tags=tags)
        except Exception as err:
            if is_record_not_found(err):
                raise RecordNotFound(record_id) from err
            if is_invalid_record(err):
                raise ToolDomainError("INVALID_ARGUMENT", str(err)) from err
            raise
        return RecordRef(record_id=str(ref.record_id), kind=ref.kind, title=ref.title)
