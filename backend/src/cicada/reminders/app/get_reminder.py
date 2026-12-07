"""用例：提醒详情（含最近的触发记录）。"""

from ..domain.model import ReminderId
from .ports import UnitOfWorkFactory
from .views import ReminderDetail, to_fire_view, to_view

RECENT_FIRES = 10


class GetReminder:
    """取一条提醒和最近 10 次触发。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, reminder_id: ReminderId) -> ReminderDetail:
        """执行。

        Raises:
            ReminderNotFoundError: 提醒不存在。
        """
        async with self._uow() as uow:
            reminder = await uow.reminders.get(reminder_id)
            fires = await uow.reminders.recent_fires(reminder_id, RECENT_FIRES)
        return ReminderDetail(
            reminder=to_view(reminder), fires=tuple(to_fire_view(f) for f in fires)
        )
