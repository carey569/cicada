"""用例：提醒列表（提醒页分组，或按状态和时间范围过滤）。"""

from ..domain.errors import InvalidReminderError
from .ports import ReminderQuery, UnitOfWorkFactory
from .views import ReminderPage, to_view

MAX_PAGE_SIZE = 100


class ListReminders:
    """分页列表。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, query: ReminderQuery) -> ReminderPage:
        """执行。

        Raises:
            InvalidReminderError: 分页参数不合法、时间范围没带时区。
        """
        if query.page < 1 or not 1 <= query.page_size <= MAX_PAGE_SIZE:
            raise InvalidReminderError("分页参数不合法")
        for value in (query.due_from, query.due_to):
            if value is not None and value.utcoffset() is None:
                raise InvalidReminderError("时间范围必须带时区")
        async with self._uow() as uow:
            items, total = await uow.reminders.query(query)
        return ReminderPage(
            items=tuple(to_view(r) for r in items),
            total=total,
            page=query.page,
            page_size=query.page_size,
        )
