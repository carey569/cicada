"""用例：时间线 / 库列表（``GET /records`` 不带 ``q``）：按 ``captured_at DESC, id DESC`` 分页。

iPhone 相册自动同步来的照片可能有几千张，默认不出现在列表里，免得把文字记录淹没；
类型筛选选了「图片」时才显示（iOS 相册同步设计 §3.5）。
"""

from ..domain.errors import InvalidRecordError
from ..domain.model import RecordKind, RecordOrigin, normalize_tags
from .ports import RecordListQuery, ReminderLookup, UnitOfWorkFactory
from .views import RecordListResult, to_record_views


class ListRecords:
    """分页列表，带上由记录创建的提醒的当前状态。"""

    def __init__(self, uow: UnitOfWorkFactory, reminders: ReminderLookup) -> None:
        self._uow = uow
        self._reminders = reminders

    async def __call__(self, query: RecordListQuery) -> RecordListResult:
        """执行。

        Raises:
            InvalidRecordError: 分页参数不对、时间没带时区。
        """
        if query.page < 1 or query.page_size < 1:
            raise InvalidRecordError("分页参数不正确")
        for value in (query.since, query.until):
            if value is not None and value.utcoffset() is None:
                raise InvalidRecordError("时间范围必须带时区")
        normalized = RecordListQuery(
            kinds=query.kinds,
            tags=tuple(normalize_tags(query.tags)),
            since=query.since,
            until=query.until,
            statuses=query.statuses,
            exclude_origins=() if RecordKind.IMAGE in query.kinds else (RecordOrigin.PHOTO_SYNC,),
            page=query.page,
            page_size=query.page_size,
        )
        async with self._uow() as uow:
            page = await uow.records.list_page(normalized)
        return RecordListResult(
            items=await to_record_views(self._reminders, page.items),
            total=page.total,
            page=query.page,
            page_size=query.page_size,
        )
