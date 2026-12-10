"""用例：新建提醒（提醒页手动新建、assistant 对话、records 识别）。"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from ..domain.model import (
    Reminder,
    ReminderSource,
    lunar_anchor,
    normalize_rrule,
    require_aware,
    validate_timezone,
)
from .ports import SUBJECT_TYPE, Clock, RecurrenceCalculator, UnitOfWorkFactory, UserPreferences
from .views import ReminderView, to_view


@dataclass(frozen=True)
class CreateReminderCommand:
    """新建提醒。

    Attributes:
        title: 标题（1–200 字）。
        fire_at: 带时区；重复提醒时是第一次（DTSTART，可以在过去）。
        note: 备注（≤ 2000 字）。
        rrule: RFC 5545 的 RRULE 部分（不带 ``RRULE:`` 前缀）；为空表示单次提醒。
        timezone: IANA 时区名；为空时用用户时区 ``user.timezone``。
        source: ``manual``（提醒页）、``chat``（对话）、``capture``（记录识别）。
        source_record_id: 从记录识别出来时的记录 ID。
        source_message_id: 从对话创建时的消息 ID。
        advance: 提前提醒（如 30 天、7 天），每一次计划时间之前各提醒一次。
    """

    title: str
    fire_at: datetime
    note: str | None = None
    rrule: str | None = None
    timezone: str | None = None
    source: ReminderSource = "manual"
    source_record_id: int | None = None
    source_message_id: int | None = None
    advance: tuple[timedelta, ...] = ()


class CreateReminder:
    """新建提醒；提交后表上的触发器唤醒 worker 重算最近的截止时间。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        recurrence: RecurrenceCalculator,
        preferences: UserPreferences,
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._recurrence = recurrence
        self._preferences = preferences

    async def __call__(self, cmd: CreateReminderCommand) -> ReminderView:
        """执行。

        Raises:
            InvalidReminderError: 参数不合法（时间没带时区、时区名无效、标题超长等）。
            ReminderInPastError: 单次提醒早于现在 60 秒以上；重复规则没有未来的次数。
            InvalidRecurrenceError: RRULE 不合法。
        """
        now = self._clock.now()
        fire_at = require_aware(cmd.fire_at, "fireAt")
        timezone = validate_timezone(cmd.timezone or await self._preferences.timezone_name())
        rrule = normalize_rrule(cmd.rrule)
        fire_at = lunar_anchor(fire_at, rrule, timezone, now)
        first_due = None
        if rrule is not None:
            await self._recurrence.validate(rrule, fire_at, timezone, now)
            first_due = await self._recurrence.first_due(rrule, fire_at, timezone, now)
        reminder = Reminder.new(
            title=cmd.title,
            note=cmd.note,
            timezone=timezone,
            anchor_at=fire_at,
            rrule=rrule,
            first_due=first_due,
            source=cmd.source,
            source_record_id=cmd.source_record_id,
            source_message_id=cmd.source_message_id,
            now=now,
            advance=cmd.advance,
        )
        async with self._uow() as uow:
            added = await uow.reminders.add(reminder)
            data: dict[str, object] = {
                "source": added.source,
                "recurring": added.recurring,
                "nextFireAt": None
                if added.next_fire_at is None
                else added.next_fire_at.isoformat(),
            }
            if added.advance:
                data["advanceMinutes"] = [int(a.total_seconds() // 60) for a in added.advance]
            if added.source_record_id is not None:
                data["sourceRecordId"] = str(added.source_record_id)
            await uow.events.append("reminders.reminder.created", SUBJECT_TYPE, str(added.id), data)
            await uow.commit()
        return to_view(added)
