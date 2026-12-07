"""完成、推迟共用：确定这次操作针对的是哪一次触发。"""

from datetime import datetime

from ..domain.errors import ReminderFireNotFoundError
from ..domain.model import MISSED_AFTER, FireId, Reminder, ReminderFire
from .ports import UnitOfWork


async def load_fire(uow: UnitOfWork, reminder: Reminder, fire_id: FireId) -> ReminderFire:
    """按 ID 取触发记录（加行锁），必须属于这个提醒。

    Raises:
        ReminderFireNotFoundError: 不存在或不属于这个提醒。
    """
    if reminder.id is None:  # pragma: no cover
        raise ValueError("提醒还没有 ID")
    fire = await uow.reminders.get_fire(fire_id, for_update=True)
    if fire is None or fire.reminder_id != reminder.id:
        raise ReminderFireNotFoundError(reminder.id, fire_id)
    return fire


async def latest_open_fire(
    uow: UnitOfWork, reminder: Reminder, now: datetime
) -> ReminderFire | None:
    """最近 24 小时内最后一条还没处理的触发。"""
    if reminder.id is None:  # pragma: no cover
        raise ValueError("提醒还没有 ID")
    return await uow.reminders.latest_unacked_fire(reminder.id, now - MISSED_AFTER)
