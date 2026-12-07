"""用例：完成提醒（提醒页、通知按钮「完成」）。按 ``fire_id`` 幂等。"""

from dataclasses import dataclass

from ..domain.errors import ReminderNotActiveError
from ..domain.model import AckAction, FireId, ReminderId, ReminderStatus
from ._fires import latest_open_fire, load_fire
from .ports import SUBJECT_TYPE, Clock, UnitOfWorkFactory
from .views import ReminderView, to_view


@dataclass(frozen=True)
class CompleteReminderCommand:
    """完成；``fire_id`` 从通知按钮来时带上。"""

    reminder_id: ReminderId
    fire_id: FireId | None = None


class CompleteReminder:
    """单次提醒 → ``done``；重复提醒只把对应的那次触发标为完成，不改状态。"""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: CompleteReminderCommand) -> ReminderView:
        """执行。已完成的单次提醒、已完成的触发再完成一次直接返回成功。

        Raises:
            ReminderNotFoundError: 提醒或触发记录不存在。
            ReminderNotActiveError: 提醒已取消。
        """
        now = self._clock.now()
        async with self._uow() as uow:
            reminder = await uow.reminders.get(cmd.reminder_id, for_update=True)
            fire = None
            if cmd.fire_id is not None:
                fire = await load_fire(uow, reminder, cmd.fire_id)
                if fire.ack_action is AckAction.COMPLETE:
                    return to_view(reminder)
            if reminder.status is ReminderStatus.CANCELLED:
                raise ReminderNotActiveError("提醒已取消")

            if not reminder.recurring:
                if reminder.status is ReminderStatus.DONE:
                    return to_view(reminder)
                if fire is None:
                    fire = await latest_open_fire(uow, reminder, now)
                reminder.complete(now)
            else:
                if fire is None:
                    fire = await latest_open_fire(uow, reminder, now)
                if fire is None:
                    return to_view(reminder)  # 完成一个还没到的「这一次」没有意义
                reminder.complete_occurrence(fire.occurrence_at, now)

            if fire is not None:
                fire.acknowledge(AckAction.COMPLETE, now)
                await uow.reminders.save_fire(fire)
            await uow.reminders.save(reminder)
            await uow.events.append(
                "reminders.reminder.completed",
                SUBJECT_TYPE,
                str(reminder.id),
                {
                    "fireId": None if fire is None or fire.id is None else str(fire.id),
                    "secondsAfterFire": None
                    if fire is None
                    else max(int((now - fire.fired_at).total_seconds()), 0),
                },
            )
            await uow.commit()
            return to_view(reminder)
