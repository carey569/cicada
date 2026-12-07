"""用例：记录详情（``GET /records/{id}``、assistant 读记录），正文按区间分段返回。"""

from dataclasses import dataclass

from ..domain.errors import InvalidRecordError
from ..domain.model import Record, RecordId, RecordKind
from .ports import ReminderLookup, UnitOfWorkFactory
from .views import RecordDetail, record_extras, to_record_views

NEWLINE_ALIGN = 200
"""截取边界向后对齐到最近的换行，最多多取这么多字。"""


@dataclass(frozen=True)
class GetRecordQuery:
    """取一条记录。``content_limit``：前端详情页默认 20000，assistant 读记录时 4000。"""

    record_id: RecordId
    content_offset: int = 0
    content_limit: int = 20_000


@dataclass(frozen=True)
class ContentSlice:
    """一段正文。"""

    text: str
    offset: int
    total_chars: int
    next_offset: int | None


def record_content(record: Record) -> str:
    """详情里显示的正文：文字记录是原文，其它是提取出的正文。"""
    if record.kind is RecordKind.TEXT:
        return record.content if record.content is not None else record.raw_text
    return record.content or ""


def slice_content(content: str, offset: int, limit: int) -> ContentSlice:
    """按 ``[offset, offset + limit)`` 截取（码点），结尾向后对齐到最近的换行（不超过 200 字）。"""
    total = len(content)
    start = min(max(offset, 0), total)
    end = min(start + max(limit, 0), total)
    if end < total:
        newline = content.find("\n", end, min(end + NEWLINE_ALIGN, total))
        if newline != -1:
            end = newline + 1
    return ContentSlice(
        text=content[start:end],
        offset=start,
        total_chars=total,
        next_offset=end if end < total else None,
    )


class GetRecord:
    """取一条未删除的记录。"""

    def __init__(self, uow: UnitOfWorkFactory, reminders: ReminderLookup) -> None:
        self._uow = uow
        self._reminders = reminders

    async def __call__(self, query: GetRecordQuery) -> RecordDetail:
        """执行。

        Raises:
            RecordNotFoundError: 不存在或已删除。
            InvalidRecordError: 区间参数不对。
        """
        if query.content_offset < 0 or query.content_limit < 1:
            raise InvalidRecordError("正文区间参数不正确")
        async with self._uow() as uow:
            record = await uow.records.get(query.record_id)
        [view] = await to_record_views(self._reminders, [record])
        part = slice_content(record_content(record), query.content_offset, query.content_limit)
        return RecordDetail(
            record=view,
            content=part.text,
            content_offset=part.offset,
            content_total_chars=part.total_chars,
            content_next_offset=part.next_offset,
            extras=record_extras(record),
        )
