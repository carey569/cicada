"""用例：删除记录时，取消由它识别出、还没触发过的提醒（共用约定第 11 节第 4 条）。

records 的 ``ReminderScheduler.cancel_for_record(record_id) -> int`` 由 records 的适配器调用它实现。
「还没触发」指 ``active`` 且一次都没推送过（``fire_count = 0``）；已经响过的、错过的、已完成的保留。
"""

from .cancel_reminder import record_cancelled
from .ports import Clock, UnitOfWorkFactory


class CancelRemindersForRecord:
    """返回取消的条数。"""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, record_id: int) -> int:
        """执行。"""
        now = self._clock.now()
        cancelled = 0
        async with self._uow() as uow:
            for reminder in await uow.reminders.list_cancellable_for_record(record_id):
                if reminder.cancel(now):
                    await uow.reminders.save(reminder)
                    await record_cancelled(uow.events, reminder, "record_deleted")
                    cancelled += 1
            await uow.commit()
        return cancelled
