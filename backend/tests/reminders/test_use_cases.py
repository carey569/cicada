"""用例：新建、修改、推迟、完成、取消、按来源记录取消、详情（内存仓储 + 假时钟）。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.reminders.app.cancel_reminder import CancelReminder, CancelReminderCommand
from cicada.reminders.app.cancel_reminders_for_record import CancelRemindersForRecord
from cicada.reminders.app.complete_reminder import CompleteReminder, CompleteReminderCommand
from cicada.reminders.app.create_reminder import CreateReminder, CreateReminderCommand
from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.app.get_reminder import GetReminder
from cicada.reminders.app.list_reminders import ListReminders
from cicada.reminders.app.ports import ReminderQuery
from cicada.reminders.app.snooze_reminder import SnoozeReminder, SnoozeReminderCommand
from cicada.reminders.app.update_reminder import UpdateReminder, UpdateReminderCommand
from cicada.reminders.app.views import ReminderView
from cicada.reminders.domain.errors import (
    InvalidRecurrenceError,
    InvalidReminderError,
    ReminderFireNotFoundError,
    ReminderInPastError,
    ReminderNotActiveError,
    ReminderNotFoundError,
)
from cicada.reminders.domain.model import AckAction, ReminderStatus
from tests.reminders.fakes import NOW, Env


class Cases:
    def __init__(self, env: Env) -> None:
        self.env = env
        f, clock = env.factory, env.clock
        self.create = CreateReminder(f, clock, env.recurrence, env.preferences)
        self.update = UpdateReminder(f, clock, env.recurrence)
        self.snooze = SnoozeReminder(f, clock)
        self.complete = CompleteReminder(f, clock)
        self.cancel = CancelReminder(f, clock)
        self.cancel_for_record = CancelRemindersForRecord(f, clock)
        self.get = GetReminder(f)
        self.list = ListReminders(f)
        self.fire_due = FireDueReminders(f, env.recurrence, env.notifier)

    async def new(self, minutes: float = 30, **kw: object) -> ReminderView:
        values: dict[str, object] = {"title": "喝水", "fire_at": NOW + timedelta(minutes=minutes)}
        values.update(kw)
        return await self.create(CreateReminderCommand(**values))  # type: ignore[arg-type]

    async def fired(self, minutes: float = 30, **kw: object) -> tuple[ReminderView, int]:
        """新建并让它到点推送，返回 (提醒, fire_id)。"""
        view = await self.new(minutes, **kw)
        self.env.clock.set(NOW + timedelta(minutes=minutes, seconds=10))
        await self.fire_due(self.env.clock.now())
        fires = await self.env.uow.reminders.recent_fires(view.id, 1)
        assert fires
        assert fires[0].id is not None
        return await self.view(view.id), fires[0].id

    async def view(self, reminder_id: int) -> ReminderView:
        return (await self.get(reminder_id)).reminder


@pytest.fixture
def env() -> Env:
    return Env()


@pytest.fixture
def cases(env: Env) -> Cases:
    return Cases(env)


# ---------------------------------------------------------------- 新建


async def test_create_single(cases: Cases, env: Env) -> None:
    view = await cases.new(30, note="  记得  ")
    assert view.status == "active"
    assert view.timezone == "Asia/Shanghai"
    assert view.next_fire_at == view.due_at == NOW + timedelta(minutes=30)
    assert view.note == "记得"
    assert view.source == "manual"
    assert env.uow.event_data("reminders.reminder.created") == [
        {
            "source": "manual",
            "recurring": False,
            "nextFireAt": (NOW + timedelta(minutes=30)).isoformat(),
        }
    ]


async def test_create_rejects_61_seconds_in_past(cases: Cases) -> None:
    with pytest.raises(ReminderInPastError):
        await cases.new(-61 / 60)


async def test_create_30_seconds_in_past_is_due_now(cases: Cases, env: Env) -> None:
    view = await cases.new(-0.5)
    assert view.next_fire_at is not None
    assert view.next_fire_at <= NOW
    report = await cases.fire_due(NOW)
    assert report.fired == 1
    assert env.notifier.reminder_pushes()


async def test_create_uses_user_timezone_and_explicit_one(cases: Cases, env: Env) -> None:
    env.preferences.timezone = "Europe/Berlin"
    assert (await cases.new()).timezone == "Europe/Berlin"
    assert (await cases.new(timezone="America/New_York")).timezone == "America/New_York"
    with pytest.raises(InvalidReminderError):
        await cases.new(timezone="Nowhere/City")


async def test_create_requires_timezone_aware_time(cases: Cases) -> None:
    with pytest.raises(InvalidReminderError):
        await cases.create(CreateReminderCommand(title="x", fire_at=datetime(2026, 12, 8, 9, 0)))


async def test_create_recurring_with_past_dtstart(cases: Cases, env: Env) -> None:
    view = await cases.new(
        -60 * 24 * 7, rrule="FREQ=DAILY", source="capture", source_record_id=12
    )  # 一周前 10:00 开始，每天 10:00
    assert view.fire_at == NOW - timedelta(days=7)
    assert view.next_fire_at == NOW  # 今天 10:00 不早于现在
    assert view.recurrence_label == "每天 10:00"
    data = env.uow.event_data("reminders.reminder.created")[0]
    assert data["recurring"] is True
    assert data["sourceRecordId"] == "12"


async def test_create_recurring_errors(cases: Cases) -> None:
    with pytest.raises(ReminderInPastError):
        await cases.new(-60 * 24 * 7, rrule="FREQ=DAILY;COUNT=2")
    with pytest.raises(InvalidRecurrenceError):
        await cases.new(rrule="FREQ=SECONDLY")


# ---------------------------------------------------------------- 修改


async def test_update_title_only_keeps_state(cases: Cases, env: Env) -> None:
    view, _ = await cases.fired()
    updated = await cases.update(
        UpdateReminderCommand(reminder_id=view.id, title="多喝水", fire_at=view.fire_at, note=None)
    )
    assert updated.status == "fired"  # 时间没变，不重新安排
    assert updated.title == "多喝水"
    assert env.uow.event_data("reminders.reminder.updated") == [{"fields": ["title"]}]


async def test_update_time_reschedules_fired_reminder(cases: Cases, env: Env) -> None:
    view, _ = await cases.fired()
    later = env.clock.now() + timedelta(hours=2)
    updated = await cases.update(UpdateReminderCommand(reminder_id=view.id, fire_at=later))
    assert updated.status == "active"
    assert updated.next_fire_at == later


async def test_update_to_recurring_and_back(cases: Cases, env: Env) -> None:
    view = await cases.new()
    recurring = await cases.update(UpdateReminderCommand(reminder_id=view.id, rrule="FREQ=WEEKLY"))
    assert recurring.rrule == "FREQ=WEEKLY"
    assert recurring.recurrence_label == "每周一 10:30"
    with pytest.raises(InvalidReminderError):
        await cases.update(UpdateReminderCommand(reminder_id=view.id, rrule=None))
    single = await cases.update(
        UpdateReminderCommand(reminder_id=view.id, rrule=None, fire_at=NOW + timedelta(days=1))
    )
    assert single.rrule is None
    assert single.next_fire_at == NOW + timedelta(days=1)
    assert env.uow.event_data("reminders.reminder.updated")[-1] == {"fields": ["fireAt", "rrule"]}


async def test_update_timezone_of_single_is_display_only(cases: Cases) -> None:
    view = await cases.new()
    updated = await cases.update(UpdateReminderCommand(reminder_id=view.id, timezone="Asia/Tokyo"))
    assert updated.timezone == "Asia/Tokyo"
    assert updated.next_fire_at == view.next_fire_at


async def test_update_without_changes_writes_no_event(cases: Cases, env: Env) -> None:
    view = await cases.new()
    await cases.update(UpdateReminderCommand(reminder_id=view.id, title="喝水"))
    assert env.uow.event_data("reminders.reminder.updated") == []


async def test_update_cancelled_or_missing(cases: Cases) -> None:
    view = await cases.new()
    await cases.cancel(CancelReminderCommand(reminder_id=view.id))
    with pytest.raises(ReminderNotActiveError):
        await cases.update(UpdateReminderCommand(reminder_id=view.id, title="x"))
    with pytest.raises(ReminderNotFoundError):
        await cases.update(UpdateReminderCommand(reminder_id=999, title="x"))


# ---------------------------------------------------------------- 推迟


async def test_snooze_by_fire_id_is_idempotent(cases: Cases, env: Env) -> None:
    view, fire_id = await cases.fired()
    command = SnoozeReminderCommand(reminder_id=view.id, option="10m", fire_id=fire_id)
    first = await cases.snooze(command)
    env.advance(seconds=20)  # 第二次点按钮在 20 秒后
    second = await cases.snooze(command)
    assert first.snooze_until == second.snooze_until
    assert second.snooze_count == 1
    assert second.status == "active"
    fire = await env.uow.reminders.get_fire(fire_id)
    assert fire is not None
    assert fire.ack_action is AckAction.SNOOZE
    assert env.uow.event_data("reminders.reminder.snoozed") == [
        {"fireId": str(fire_id), "option": "10m", "until": first.snooze_until.isoformat()}  # type: ignore[union-attr]
    ]


async def test_snoozed_single_fires_again_as_snoozed(cases: Cases, env: Env) -> None:
    view, _ = await cases.fired()
    await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="10m"))
    env.advance(minutes=10)
    await cases.fire_due(env.clock.now())
    fires = await env.uow.reminders.recent_fires(view.id, 5)
    assert [f.kind.value for f in fires] == ["snoozed", "scheduled"]
    assert fires[0].occurrence_at == NOW + timedelta(minutes=30)
    assert (await cases.view(view.id)).status == "fired"


async def test_cannot_snooze_single_before_it_fires(cases: Cases) -> None:
    view = await cases.new()
    with pytest.raises(ReminderNotActiveError, match="直接修改时间"):
        await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="1h"))


async def test_snooze_missed_single_without_fire_record(cases: Cases, env: Env) -> None:
    view = await cases.new()
    env.clock.set(NOW + timedelta(days=2))
    await cases.fire_due(env.clock.now())
    assert (await cases.view(view.id)).status == "missed"
    snoozed = await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="tonight"))
    assert snoozed.status == "active"


async def test_snooze_recurring_requires_recent_fire(cases: Cases, env: Env) -> None:
    view = await cases.new(30, rrule="FREQ=DAILY")
    with pytest.raises(ReminderNotActiveError):
        await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="10m"))
    env.clock.set(NOW + timedelta(minutes=31))
    await cases.fire_due(env.clock.now())
    snoozed = await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="10m"))
    assert snoozed.status == "active"
    assert snoozed.next_fire_at == NOW + timedelta(minutes=41)
    assert snoozed.due_at == NOW + timedelta(days=1, minutes=30)


async def test_snooze_errors(cases: Cases) -> None:
    view, fire_id = await cases.fired()
    with pytest.raises(ReminderFireNotFoundError):
        await cases.snooze(
            SnoozeReminderCommand(reminder_id=view.id, option="10m", fire_id=fire_id + 1)
        )
    with pytest.raises(InvalidReminderError):
        await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="custom"))
    await cases.complete(CompleteReminderCommand(reminder_id=view.id))
    with pytest.raises(ReminderNotActiveError):
        await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="10m"))


# ---------------------------------------------------------------- 完成


async def test_complete_single_by_fire_id_twice(cases: Cases, env: Env) -> None:
    view, fire_id = await cases.fired()
    env.advance(minutes=5)
    done = await cases.complete(CompleteReminderCommand(reminder_id=view.id, fire_id=fire_id))
    again = await cases.complete(CompleteReminderCommand(reminder_id=view.id, fire_id=fire_id))
    assert done.status == again.status == "done"
    assert env.uow.event_data("reminders.reminder.completed") == [
        {"fireId": str(fire_id), "secondsAfterFire": 300}
    ]
    fire = await env.uow.reminders.get_fire(fire_id)
    assert fire is not None
    assert fire.ack_action is AckAction.COMPLETE
    with pytest.raises(ReminderNotActiveError):
        await cases.snooze(
            SnoozeReminderCommand(reminder_id=view.id, option="10m", fire_id=fire_id)
        )


async def test_complete_before_due(cases: Cases, env: Env) -> None:
    view = await cases.new()
    done = await cases.complete(CompleteReminderCommand(reminder_id=view.id))
    assert done.status == "done"
    assert done.next_fire_at is None
    assert env.uow.event_data("reminders.reminder.completed") == [
        {"fireId": None, "secondsAfterFire": None}
    ]


async def test_complete_recurring_occurrence_keeps_series(cases: Cases, env: Env) -> None:
    view = await cases.new(30, rrule="FREQ=DAILY")
    noop = await cases.complete(CompleteReminderCommand(reminder_id=view.id))
    assert noop.status == "active"
    assert env.uow.event_data("reminders.reminder.completed") == []
    env.clock.set(NOW + timedelta(minutes=31))
    await cases.fire_due(env.clock.now())
    await cases.snooze(SnoozeReminderCommand(reminder_id=view.id, option="1h"))
    fires = await env.uow.reminders.recent_fires(view.id, 1)
    done = await cases.complete(CompleteReminderCommand(reminder_id=view.id, fire_id=fires[0].id))
    assert done.status == "active"
    assert done.snooze_until is None  # 推迟的正是这一次
    assert done.next_fire_at == NOW + timedelta(days=1, minutes=30)


async def test_complete_cancelled_fails(cases: Cases) -> None:
    view = await cases.new()
    await cases.cancel(CancelReminderCommand(reminder_id=view.id))
    with pytest.raises(ReminderNotActiveError):
        await cases.complete(CompleteReminderCommand(reminder_id=view.id))


# ---------------------------------------------------------------- 取消


async def test_cancel_is_idempotent_and_records_reason(cases: Cases, env: Env) -> None:
    view = await cases.new(source="capture", source_record_id=3)
    first = await cases.cancel(CancelReminderCommand(reminder_id=view.id, reason="undo"))
    second = await cases.cancel(CancelReminderCommand(reminder_id=view.id))
    assert first.status == second.status == "cancelled"
    assert env.uow.event_data("reminders.reminder.cancelled") == [
        {"reason": "undo", "source": "capture"}
    ]


async def test_cancel_done_fails(cases: Cases) -> None:
    view = await cases.new()
    await cases.complete(CompleteReminderCommand(reminder_id=view.id))
    with pytest.raises(ReminderNotActiveError):
        await cases.cancel(CancelReminderCommand(reminder_id=view.id))


async def test_cancel_for_record_only_unfired(cases: Cases, env: Env) -> None:
    pending = await cases.new(60 * 24, source="capture", source_record_id=7)
    recurring = await cases.new(60 * 24, rrule="FREQ=DAILY", source="capture", source_record_id=7)
    fired, _ = await cases.fired(30, source="capture", source_record_id=7)
    other = await cases.new(60 * 24, source="capture", source_record_id=8)
    assert await cases.cancel_for_record(7) == 2
    assert (await cases.view(pending.id)).status == "cancelled"
    assert (await cases.view(recurring.id)).status == "cancelled"
    assert (await cases.view(fired.id)).status == "fired"
    assert (await cases.view(other.id)).status == "active"
    assert env.uow.event_data("reminders.reminder.cancelled") == [
        {"reason": "record_deleted", "source": "capture"},
        {"reason": "record_deleted", "source": "capture"},
    ]
    assert await cases.cancel_for_record(7) == 0


# ---------------------------------------------------------------- 查询


async def test_get_and_list(cases: Cases) -> None:
    view, fire_id = await cases.fired()
    detail = await cases.get(view.id)
    assert [f.id for f in detail.fires] == [fire_id]
    assert detail.fires[0].delivery_status == "sent"
    page = await cases.list(ReminderQuery(statuses=(ReminderStatus.FIRED,)))
    assert page.total == 1
    assert page.items[0].id == view.id
    with pytest.raises(InvalidReminderError):
        await cases.list(ReminderQuery(page_size=101))
    with pytest.raises(InvalidReminderError):
        await cases.list(ReminderQuery(due_from=datetime(2026, 1, 1)))
    with pytest.raises(ReminderNotFoundError):
        await cases.get(999)
    assert NOW.tzinfo is UTC
