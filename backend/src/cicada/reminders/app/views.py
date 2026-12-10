"""用例返回给调用方（路由、assistant / records 的适配器）的结果对象。"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from ..domain.advance_label import describe_advance
from ..domain.model import Reminder, ReminderFire, ReminderSource
from ..domain.recurrence_label import describe_recurrence


@dataclass(frozen=True)
class ReminderView:
    """一条提醒。时间都是 UTC；``fire_at`` 即 ``anchor_at``（重复提醒是第一次的时间）。

    ``next_fire_at`` 是下一次正式提醒（含推迟，不含提前提醒）；提前提醒看 ``next_notice_at``。
    """

    id: int
    title: str
    note: str | None
    status: str
    timezone: str
    fire_at: datetime
    rrule: str | None
    recurrence_label: str | None
    due_at: datetime | None
    next_fire_at: datetime | None
    snooze_until: datetime | None
    last_fired_at: datetime | None
    source: ReminderSource
    source_record_id: int | None
    source_message_id: int | None
    fire_count: int
    snooze_count: int
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None
    advance: tuple[timedelta, ...] = ()
    advance_label: str | None = None
    next_notice_at: datetime | None = None


@dataclass(frozen=True)
class ReminderFireView:
    """一次触发记录。"""

    id: int
    kind: str
    occurrence_at: datetime
    fired_at: datetime
    late_seconds: int
    skipped_count: int
    delivery_status: str
    ack_action: str | None
    acked_at: datetime | None
    lead_seconds: int = 0


@dataclass(frozen=True)
class ReminderDetail:
    """提醒详情：提醒本身加最近的触发记录（新的在前）。"""

    reminder: ReminderView
    fires: tuple[ReminderFireView, ...]


@dataclass(frozen=True)
class ReminderPage:
    """分页结果。"""

    items: tuple[ReminderView, ...]
    total: int
    page: int
    page_size: int


def to_view(reminder: Reminder) -> ReminderView:
    """领域对象 → 结果对象。"""
    if reminder.id is None:  # pragma: no cover  保存后才会转换
        raise ValueError("提醒还没有 ID")
    return ReminderView(
        id=reminder.id,
        title=reminder.title,
        note=reminder.note,
        status=reminder.status.value,
        timezone=reminder.timezone,
        fire_at=reminder.anchor_at,
        rrule=reminder.rrule,
        recurrence_label=describe_recurrence(reminder.rrule, reminder.anchor_at, reminder.timezone),
        due_at=reminder.due_at,
        next_fire_at=reminder.next_reminder_at,
        snooze_until=reminder.snooze_until,
        last_fired_at=reminder.last_fired_at,
        source=reminder.source,
        source_record_id=reminder.source_record_id,
        source_message_id=reminder.source_message_id,
        fire_count=reminder.fire_count,
        snooze_count=reminder.snooze_count,
        completed_at=reminder.completed_at,
        cancelled_at=reminder.cancelled_at,
        created_at=reminder.created_at,
        updated_at=reminder.updated_at,
        advance=reminder.advance,
        advance_label=describe_advance(reminder.advance),
        next_notice_at=reminder.notice_at,
    )


def to_fire_view(fire: ReminderFire) -> ReminderFireView:
    """触发记录 → 结果对象。"""
    if fire.id is None:  # pragma: no cover
        raise ValueError("触发记录还没有 ID")
    return ReminderFireView(
        id=fire.id,
        kind=fire.kind.value,
        occurrence_at=fire.occurrence_at,
        fired_at=fire.fired_at,
        late_seconds=fire.late_seconds,
        skipped_count=fire.skipped_count,
        delivery_status=fire.delivery_status.value,
        ack_action=None if fire.ack_action is None else fire.ack_action.value,
        acked_at=fire.acked_at,
        lead_seconds=fire.lead_seconds,
    )
