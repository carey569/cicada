"""用例：时间线 / 库列表（``GET /records`` 不带 ``q``）：按 ``captured_at DESC, id DESC`` 分页。"""

from ..domain.errors import InvalidRecordError
from ..domain.model import normalize_tags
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
