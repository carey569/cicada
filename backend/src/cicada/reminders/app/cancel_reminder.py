"""用例：取消提醒（删除接口也是取消，保留历史）。"""

from dataclasses import dataclass
from typing import Literal

from ..domain.model import Reminder, ReminderId
from .ports import SUBJECT_TYPE, Clock, EventLog, UnitOfWorkFactory
from .views import ReminderView, to_view

type CancelReason = Literal["user", "undo", "chat", "record_deleted"]


@dataclass(frozen=True)
class CancelReminderCommand:
    """取消。

    Attributes:
        reason: ``user`` 提醒页删除；``undo`` 撤销自动识别出的提醒（反馈调优的信号）；
            ``chat`` 对话里取消；``record_deleted`` 删除来源记录时连带取消。
    """

    reminder_id: ReminderId
    reason: CancelReason = "user"


async def record_cancelled(events: EventLog, reminder: Reminder, reason: CancelReason) -> None:
    """写 ``reminders.reminder.cancelled`` 事件。"""
    await events.append(
        "reminders.reminder.cancelled",
        SUBJECT_TYPE,
        str(reminder.id),
        {"reason": reason, "source": reminder.source},
    )


class CancelReminder:
    """取消；已取消的再取消直接返回成功。"""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: CancelReminderCommand) -> ReminderView:
        """执行。

        Raises:
            ReminderNotFoundError: 提醒不存在。
            ReminderNotActiveError: 提醒已完成。
        """
        now = self._clock.now()
        async with self._uow() as uow:
            reminder = await uow.reminders.get(cmd.reminder_id, for_update=True)
            if reminder.cancel(now):
                await uow.reminders.save(reminder)
                await record_cancelled(uow.events, reminder, cmd.reason)
                await uow.commit()
            return to_view(reminder)
