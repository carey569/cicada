"""用例：推迟提醒（提醒页、通知按钮「10 分钟后」）。按 ``fire_id`` 幂等。"""

from dataclasses import dataclass
from datetime import datetime

from ..domain.errors import ReminderNotActiveError
from ..domain.model import AckAction, FireId, FireKind, ReminderFire, ReminderId, ReminderStatus
from ..domain.snooze import SnoozeHours, SnoozeOption, resolve_snooze_until
from ._fires import latest_open_fire, load_fire
from .ports import SUBJECT_TYPE, Clock, UnitOfWorkFactory
from .views import ReminderView, to_view


@dataclass(frozen=True)
class SnoozeReminderCommand:
    """推迟。

    Attributes:
        option: ``10m``、``1h``、``tonight``、``tomorrow-morning``、``custom``。
        until: ``custom`` 时必填（带时区）。
        fire_id: 从通知按钮来时带上，精确定位是哪一次触发；同一个 ``fire_id`` 只推迟一次。
    """

    reminder_id: ReminderId
    option: SnoozeOption
    until: datetime | None = None
    fire_id: FireId | None = None


class SnoozeReminder:
    """推迟一次已推送（或错过）的提醒。"""

    def __init__(
        self, uow: UnitOfWorkFactory, clock: Clock, hours: SnoozeHours | None = None
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._hours = hours or SnoozeHours()

    async def __call__(self, cmd: SnoozeReminderCommand) -> ReminderView:
        """执行。

        Raises:
            ReminderNotFoundError: 提醒或触发记录不存在。
            ReminderNotActiveError: 已完成 / 已取消；没有可推迟的触发；单次提醒还没到点。
            InvalidReminderError: 推迟选项或自定义时间不合法。
        """
        now = self._clock.now()
        async with self._uow() as uow:
            reminder = await uow.reminders.get(cmd.reminder_id, for_update=True)
            if reminder.status in (ReminderStatus.DONE, ReminderStatus.CANCELLED):
                raise ReminderNotActiveError("提醒已经完成或取消，不能推迟")
            fire: ReminderFire | None
            if cmd.fire_id is not None:
                fire = await load_fire(uow, reminder, cmd.fire_id)
                if fire.ack_action is AckAction.SNOOZE:
                    return to_view(reminder)  # 通知按钮点了两次 / 页面补做：不再推迟一次
            else:
                fire = await latest_open_fire(uow, reminder, now)

            if fire is not None and fire.kind is FireKind.ADVANCE:
                raise ReminderNotActiveError("提前提醒不能推迟，到时间还会正式提醒")
            if fire is not None:
                occurrence = fire.occurrence_at
            elif reminder.can_snooze_without_fire:
                occurrence = reminder.snoozed_occurrence_at or reminder.due_at or now
            elif reminder.recurring:
                raise ReminderNotActiveError("最近 24 小时内没有可以推迟的提醒")
            else:
                raise ReminderNotActiveError("还没到点的提醒请直接修改时间")

            until = resolve_snooze_until(
                cmd.option, now=now, timezone=reminder.timezone, until=cmd.until, hours=self._hours
            )
            if fire is not None:
                fire.acknowledge(AckAction.SNOOZE, now)
            reminder.snooze(until, now, occurrence)
            await uow.reminders.save(reminder)
            if fire is not None:
                await uow.reminders.save_fire(fire)
            await uow.events.append(
                "reminders.reminder.snoozed",
                SUBJECT_TYPE,
                str(reminder.id),
                {
                    "fireId": None if fire is None or fire.id is None else str(fire.id),
                    "option": cmd.option,
                    "until": until.isoformat(),
                },
            )
            await uow.commit()
            return to_view(reminder)
