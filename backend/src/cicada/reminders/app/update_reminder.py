"""用例：修改提醒（PATCH 语义：只改传了的字段）。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from ..domain.errors import InvalidReminderError
from ..domain.model import (
    ReminderId,
    lunar_anchor,
    normalize_advance,
    normalize_note,
    normalize_rrule,
    normalize_title,
    require_aware,
    validate_timezone,
)
from .ports import SUBJECT_TYPE, Clock, RecurrenceCalculator, UnitOfWorkFactory
from .views import ReminderView, to_view


class Unset(Enum):
    """「没有传这个字段」的标记（与显式传 None 区分）。"""

    UNSET = "UNSET"


UNSET = Unset.UNSET


@dataclass(frozen=True)
class UpdateReminderCommand:
    """修改提醒；没传的字段保持 ``UNSET``。

    Attributes:
        title: 新标题。
        note: 新备注；None 表示清空。
        fire_at: 新时间（带时区）；重复提醒是新的 DTSTART。
        rrule: 新规则；None 表示改成单次提醒（此时必须同时给出 ``fire_at``）。
        timezone: 新时区。
        advance: 新的提前提醒；空元组表示去掉提前提醒。
    """

    reminder_id: ReminderId
    title: str | Unset = UNSET
    note: str | Unset | None = UNSET
    fire_at: datetime | Unset = UNSET
    rrule: str | Unset | None = UNSET
    timezone: str | Unset = UNSET
    advance: tuple[timedelta, ...] | Unset = UNSET


class UpdateReminder:
    """时间、规则、时区有实际变化时走 ``reschedule``（重新校验、清空推迟、回到 active）；
    只改标题 / 备注时只改文字。"""

    def __init__(
        self, uow: UnitOfWorkFactory, clock: Clock, recurrence: RecurrenceCalculator
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._recurrence = recurrence

    async def __call__(self, cmd: UpdateReminderCommand) -> ReminderView:
        """执行。

        Raises:
            ReminderNotFoundError: 提醒不存在。
            ReminderNotActiveError: 对已完成 / 已取消的提醒改时间；对已取消的提醒改文字。
            ReminderInPastError: 新时间早于现在 60 秒以上；新规则没有未来的次数。
            InvalidRecurrenceError: RRULE 不合法。
            InvalidReminderError: 参数不合法。
        """
        now = self._clock.now()
        async with self._uow() as uow:
            reminder = await uow.reminders.get(cmd.reminder_id, for_update=True)
            changed: list[str] = []

            anchor = reminder.anchor_at
            if not isinstance(cmd.fire_at, Unset):
                anchor = require_aware(cmd.fire_at, "fireAt")
            rrule = reminder.rrule
            if not isinstance(cmd.rrule, Unset):
                rrule = normalize_rrule(cmd.rrule)
                if rrule is None and reminder.recurring and isinstance(cmd.fire_at, Unset):
                    raise InvalidReminderError("改成单次提醒时需要同时给出时间 fireAt")
            timezone = reminder.timezone
            if not isinstance(cmd.timezone, Unset):
                timezone = validate_timezone(cmd.timezone)

            if not isinstance(cmd.fire_at, Unset) or rrule != reminder.rrule:
                anchor = lunar_anchor(anchor, rrule, timezone, now)
            anchor_changed = anchor != reminder.anchor_at
            rrule_changed = rrule != reminder.rrule
            tz_changed = timezone != reminder.timezone
            if anchor_changed or rrule_changed or (tz_changed and rrule is not None):
                first_due = None
                if rrule is not None:
                    await self._recurrence.validate(rrule, anchor, timezone, now)
                    first_due = await self._recurrence.first_due(rrule, anchor, timezone, now)
                reminder.reschedule(
                    anchor_at=anchor, rrule=rrule, timezone=timezone, first_due=first_due, now=now
                )
                changed += [
                    name
                    for name, flag in (
                        ("fireAt", anchor_changed),
                        ("rrule", rrule_changed),
                        ("timezone", tz_changed),
                    )
                    if flag
                ]
            elif tz_changed:
                reminder.set_display_timezone(timezone, now)
                changed.append("timezone")

            if not isinstance(cmd.title, Unset) and normalize_title(cmd.title) != reminder.title:
                reminder.rename(cmd.title, now)
                changed.append("title")
            if not isinstance(cmd.note, Unset) and normalize_note(cmd.note) != reminder.note:
                reminder.set_note(cmd.note, now)
                changed.append("note")
            if (
                not isinstance(cmd.advance, Unset)
                and normalize_advance(cmd.advance) != reminder.advance
            ):
                reminder.set_advance(cmd.advance, now)
                changed.append("advance")

            if changed:
                await uow.reminders.save(reminder)
                await uow.events.append(
                    "reminders.reminder.updated",
                    SUBJECT_TYPE,
                    str(reminder.id),
                    {"fields": changed},
                )
                await uow.commit()
            return to_view(reminder)
