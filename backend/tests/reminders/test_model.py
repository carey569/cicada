"""Reminder 的状态流转（详细设计 §2.3 表格的每一格）和到点规则（§2.4）。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.reminders.domain.errors import (
    InvalidReminderError,
    ReminderInPastError,
    ReminderNotActiveError,
)
from cicada.reminders.domain.model import (
    AckAction,
    DeliveryStatus,
    FireKind,
    RecurrenceWindow,
    Reminder,
    ReminderFire,
    ReminderStatus,
)
from tests.reminders.fakes import NOW

HOUR = timedelta(hours=1)


def single(at: datetime = NOW + HOUR, **kw: object) -> Reminder:
    values: dict[str, object] = {
        "title": "给妈妈打电话",
        "note": None,
        "timezone": "Asia/Shanghai",
        "anchor_at": at,
        "rrule": None,
        "first_due": None,
        "source": "manual",
        "source_record_id": None,
        "source_message_id": None,
        "now": NOW,
    }
    values.update(kw)
    reminder = Reminder.new(**values)  # type: ignore[arg-type]
    reminder.id = 1
    return reminder


def daily(first_due: datetime = NOW + HOUR) -> Reminder:
    reminder = Reminder.new(
        title="吃药",
        note=None,
        timezone="Asia/Shanghai",
        anchor_at=first_due - timedelta(days=10),
        rrule="FREQ=DAILY",
        first_due=first_due,
        source="chat",
        source_record_id=None,
        source_message_id=9,
        now=NOW,
    )
    reminder.id = 2
    return reminder


def fired_single() -> Reminder:
    reminder = single(NOW)
    reminder.fire(NOW + timedelta(minutes=1), None)
    return reminder


def missed_single() -> Reminder:
    reminder = single(NOW)
    reminder.fire(NOW + timedelta(hours=25), None)
    return reminder


def done_single() -> Reminder:
    reminder = single()
    reminder.complete(NOW)
    return reminder


def cancelled_single() -> Reminder:
    reminder = single()
    reminder.cancel(NOW)
    return reminder


STATES = {
    "active": single,
    "fired": fired_single,
    "missed": missed_single,
    "done": done_single,
    "cancelled": cancelled_single,
}


# ---------------------------------------------------------------- 新建


def test_single_in_past_beyond_tolerance_is_rejected() -> None:
    with pytest.raises(ReminderInPastError):
        single(NOW - timedelta(seconds=61))


def test_single_slightly_in_past_is_due_now() -> None:
    reminder = single(NOW - timedelta(seconds=30))
    assert reminder.status is ReminderStatus.ACTIVE
    assert reminder.next_fire_at is not None
    assert reminder.next_fire_at <= NOW


def test_recurring_without_future_occurrence_is_rejected() -> None:
    with pytest.raises(ReminderInPastError):
        single(NOW - timedelta(days=3), rrule="FREQ=DAILY;COUNT=1", first_due=None)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"title": "  "},
        {"title": "长" * 201},
        {"note": "长" * 2001},
        {"timezone": "Mars/Base"},
        {"anchor_at": datetime(2026, 12, 8, 9, 0)},
        {"source": "email"},
    ],
)
def test_invalid_arguments(kwargs: dict[str, object]) -> None:
    with pytest.raises(InvalidReminderError):
        single(**kwargs)  # type: ignore[arg-type]


def test_rrule_is_normalized() -> None:
    reminder = single(rrule=" rrule:freq=weekly;byday=mo ", first_due=NOW + HOUR)
    assert reminder.rrule == "FREQ=WEEKLY;BYDAY=MO"
    assert reminder.recurring


# ---------------------------------------------------------------- 单次提醒到点


def test_fire_on_time_pushes_and_marks_fired() -> None:
    reminder = single(NOW)
    outcome = reminder.fire(NOW + timedelta(minutes=1), None)
    assert outcome.deliver
    assert outcome.kind is FireKind.SCHEDULED
    assert outcome.occurrence_at == NOW
    assert outcome.late_seconds == 60
    assert reminder.status is ReminderStatus.FIRED
    assert reminder.next_fire_at is None
    assert reminder.fire_count == 1
    assert reminder.last_fired_at == NOW + timedelta(minutes=1)


def test_fire_within_24h_still_pushes() -> None:
    reminder = single(NOW)
    outcome = reminder.fire(NOW + timedelta(hours=23, minutes=59), None)
    assert outcome.deliver
    assert reminder.status is ReminderStatus.FIRED


def test_fire_more_than_24h_late_is_missed() -> None:
    reminder = single(NOW)
    outcome = reminder.fire(NOW + timedelta(hours=25), None)
    assert not outcome.deliver
    assert outcome.kind is FireKind.MISSED
    assert reminder.status is ReminderStatus.MISSED
    assert reminder.fire_count == 0
    assert reminder.next_fire_at is None


def test_fire_before_due_is_rejected() -> None:
    with pytest.raises(ReminderNotActiveError):
        single().fire(NOW, None)
    with pytest.raises(ReminderNotActiveError):
        fired_single().fire(NOW + HOUR, None)


def test_snoozed_single_fires_as_snoozed() -> None:
    reminder = fired_single()
    reminder.snooze(NOW + timedelta(minutes=11), NOW + timedelta(minutes=1), NOW)
    assert reminder.status is ReminderStatus.ACTIVE
    assert reminder.next_fire_at == NOW + timedelta(minutes=11)
    outcome = reminder.fire(NOW + timedelta(minutes=12), None)
    assert outcome.kind is FireKind.SNOOZED
    assert outcome.deliver
    assert outcome.occurrence_at == NOW  # 被推迟的那次
    assert outcome.late_seconds == 60  # 相对推迟时间
    assert reminder.status is ReminderStatus.FIRED
    assert reminder.snooze_until is None
    assert reminder.snoozed_occurrence_at is None


# ---------------------------------------------------------------- §2.3 表格


@pytest.mark.parametrize(
    ("state", "allowed"),
    [("active", False), ("fired", True), ("missed", True), ("done", False), ("cancelled", False)],
)
def test_snooze_matrix(state: str, allowed: bool) -> None:
    reminder = STATES[state]()
    until = NOW + timedelta(days=2)
    if allowed:
        reminder.snooze(until, NOW + timedelta(days=1, hours=2), NOW)
        assert reminder.status is ReminderStatus.ACTIVE
        assert reminder.next_fire_at == until
        assert reminder.snooze_count == 1
    else:
        with pytest.raises(ReminderNotActiveError):
            reminder.snooze(until, NOW + timedelta(days=1, hours=2), NOW)


def test_snoozed_single_can_be_snoozed_again() -> None:
    reminder = fired_single()
    reminder.snooze(NOW + HOUR, NOW + timedelta(minutes=2), NOW)
    reminder.snooze(NOW + 2 * HOUR, NOW + timedelta(minutes=3), NOW)
    assert reminder.next_fire_at == NOW + 2 * HOUR
    assert reminder.snooze_count == 2


def test_snooze_until_must_be_in_future() -> None:
    with pytest.raises(InvalidReminderError):
        fired_single().snooze(NOW, NOW + timedelta(minutes=1), NOW)


@pytest.mark.parametrize(
    ("state", "result"),
    [("active", True), ("fired", True), ("missed", True), ("done", False), ("cancelled", None)],
)
def test_complete_matrix(state: str, result: bool | None) -> None:
    reminder = STATES[state]()
    if result is None:
        with pytest.raises(ReminderNotActiveError):
            reminder.complete(NOW + timedelta(days=2))
        return
    assert reminder.complete(NOW + timedelta(days=2)) is result
    assert reminder.status is ReminderStatus.DONE
    assert reminder.next_fire_at is None


@pytest.mark.parametrize(
    ("state", "result"),
    [("active", True), ("fired", True), ("missed", True), ("done", None), ("cancelled", False)],
)
def test_cancel_matrix(state: str, result: bool | None) -> None:
    reminder = STATES[state]()
    if result is None:
        with pytest.raises(ReminderNotActiveError):
            reminder.cancel(NOW + timedelta(days=2))
        return
    assert reminder.cancel(NOW + timedelta(days=2)) is result
    assert reminder.status is ReminderStatus.CANCELLED
    assert reminder.next_fire_at is None


@pytest.mark.parametrize(
    ("state", "allowed"),
    [("active", True), ("fired", True), ("missed", True), ("done", False), ("cancelled", False)],
)
def test_reschedule_matrix(state: str, allowed: bool) -> None:
    reminder = STATES[state]()
    later = NOW + timedelta(days=3)
    now = NOW + timedelta(days=1, hours=2)
    if allowed:
        reminder.reschedule(
            anchor_at=later, rrule=None, timezone="Asia/Shanghai", first_due=None, now=now
        )
        assert reminder.status is ReminderStatus.ACTIVE
        assert (reminder.anchor_at, reminder.due_at, reminder.next_fire_at) == (later, later, later)
        assert reminder.snooze_until is None
    else:
        with pytest.raises(ReminderNotActiveError):
            reminder.reschedule(
                anchor_at=later, rrule=None, timezone="Asia/Shanghai", first_due=None, now=now
            )


def test_reschedule_into_past_is_rejected() -> None:
    with pytest.raises(ReminderInPastError):
        fired_single().reschedule(
            anchor_at=NOW - HOUR, rrule=None, timezone="Asia/Shanghai", first_due=None, now=NOW
        )


@pytest.mark.parametrize(
    ("state", "allowed"),
    [("active", True), ("fired", True), ("missed", True), ("done", True), ("cancelled", False)],
)
def test_rename_matrix(state: str, allowed: bool) -> None:
    reminder = STATES[state]()
    if allowed:
        reminder.rename("新标题", NOW)
        reminder.set_note("备注", NOW)
        assert (reminder.title, reminder.note) == ("新标题", "备注")
    else:
        with pytest.raises(ReminderNotActiveError):
            reminder.rename("新标题", NOW)


# ---------------------------------------------------------------- 重复提醒


def test_recurring_fire_advances_and_stays_active() -> None:
    reminder = daily(NOW)
    window = RecurrenceWindow(latest_due=NOW, skipped=0, next_after_now=NOW + timedelta(days=1))
    outcome = reminder.fire(NOW + timedelta(seconds=5), window)
    assert outcome.deliver
    assert outcome.kind is FireKind.SCHEDULED
    assert reminder.status is ReminderStatus.ACTIVE
    assert reminder.due_at == reminder.next_fire_at == NOW + timedelta(days=1)
    assert reminder.fire_count == 1


def test_recurring_downtime_pushes_latest_only() -> None:
    reminder = daily(NOW - timedelta(days=3))
    now = NOW + timedelta(minutes=30)
    window = RecurrenceWindow(latest_due=NOW, skipped=3, next_after_now=NOW + timedelta(days=1))
    outcome = reminder.fire(now, window)
    assert outcome.deliver
    assert outcome.occurrence_at == NOW
    assert outcome.skipped == 3
    assert reminder.due_at == NOW + timedelta(days=1)


def test_recurring_latest_older_than_24h_is_missed_but_active() -> None:
    reminder = daily(NOW - timedelta(days=3))
    window = RecurrenceWindow(
        latest_due=NOW - timedelta(days=2), skipped=1, next_after_now=NOW + HOUR
    )
    outcome = reminder.fire(NOW, window)
    assert not outcome.deliver
    assert outcome.kind is FireKind.MISSED
    assert reminder.status is ReminderStatus.ACTIVE
    assert reminder.next_fire_at == NOW + HOUR


def test_recurring_series_end_marks_done() -> None:
    reminder = daily(NOW)
    outcome = reminder.fire(NOW, RecurrenceWindow(latest_due=NOW, skipped=0, next_after_now=None))
    assert outcome.deliver
    assert reminder.status is ReminderStatus.DONE
    assert reminder.next_fire_at is None


def test_recurring_requires_window_for_scheduled_occurrence() -> None:
    with pytest.raises(ValueError, match="RecurrenceWindow"):
        daily(NOW).fire(NOW, None)


def test_recurring_snooze_fires_snoozed_occurrence() -> None:
    reminder = daily(NOW + timedelta(days=1))
    occurrence = NOW
    reminder.snooze(NOW + timedelta(minutes=10), NOW, occurrence)
    assert reminder.next_fire_at == NOW + timedelta(minutes=10)
    now = NOW + timedelta(minutes=10)
    assert reminder.is_snooze_due(now)
    outcome = reminder.fire(now, None)
    assert outcome.kind is FireKind.SNOOZED
    assert outcome.occurrence_at == occurrence
    assert reminder.due_at == NOW + timedelta(days=1)  # 计划的下一次不变
    assert reminder.next_fire_at == NOW + timedelta(days=1)


def test_new_occurrence_voids_pending_snooze() -> None:
    reminder = daily(NOW)
    reminder.snooze(NOW + 2 * HOUR, NOW - timedelta(minutes=1), NOW - timedelta(days=1))
    assert reminder.next_fire_at == NOW
    assert not reminder.is_snooze_due(NOW)
    reminder.fire(
        NOW, RecurrenceWindow(latest_due=NOW, skipped=0, next_after_now=NOW + timedelta(days=1))
    )
    assert reminder.snooze_until is None
    assert reminder.snoozed_occurrence_at is None
    assert reminder.next_fire_at == NOW + timedelta(days=1)


def test_complete_occurrence_keeps_status_and_clears_matching_snooze() -> None:
    reminder = daily(NOW + timedelta(days=1))
    reminder.snooze(NOW + HOUR, NOW, NOW)
    reminder.complete_occurrence(NOW - timedelta(days=1), NOW)
    assert reminder.snooze_until is not None  # 不是推迟的那次，不动
    reminder.complete_occurrence(NOW, NOW)
    assert reminder.snooze_until is None
    assert reminder.status is ReminderStatus.ACTIVE
    assert reminder.next_fire_at == NOW + timedelta(days=1)
    with pytest.raises(ValueError, match="complete_occurrence"):
        reminder.complete(NOW)


def test_recurring_cannot_be_snoozed_after_cancel() -> None:
    reminder = daily()
    reminder.cancel(NOW)
    with pytest.raises(ReminderNotActiveError):
        reminder.snooze(NOW + HOUR, NOW, NOW)
    with pytest.raises(ReminderNotActiveError):
        reminder.complete_occurrence(NOW, NOW)


# ---------------------------------------------------------------- 触发记录


def test_fire_record_from_outcome_and_acknowledge() -> None:
    reminder = single(NOW)
    outcome = reminder.fire(NOW + timedelta(minutes=3), None)
    fire = ReminderFire.from_outcome(1, outcome, NOW + timedelta(minutes=3))
    assert fire.delivery_status is DeliveryStatus.PENDING
    assert fire.delivery_attempted_at == NOW + timedelta(minutes=3)
    fire.record_delivery(0, 2)
    assert fire.delivery_status is DeliveryStatus.FAILED
    fire.record_delivery(1, 1)
    assert fire.delivery_status is DeliveryStatus.SENT
    assert fire.acknowledge(AckAction.SNOOZE, NOW)
    assert not fire.acknowledge(AckAction.SNOOZE, NOW)
    assert fire.acknowledge(AckAction.COMPLETE, NOW)
    with pytest.raises(ReminderNotActiveError):
        fire.acknowledge(AckAction.SNOOZE, NOW)
    assert not fire.is_stale(NOW + timedelta(hours=23))
    assert fire.is_stale(NOW + timedelta(hours=25))


def test_missed_outcome_is_recorded_as_skipped() -> None:
    reminder = single(NOW)
    outcome = reminder.fire(NOW + timedelta(hours=30), None)
    fire = ReminderFire.from_outcome(1, outcome, NOW + timedelta(hours=30))
    assert fire.delivery_status is DeliveryStatus.SKIPPED
    assert fire.delivery_attempted_at is None
    assert outcome.as_event_data(5) == {
        "fireId": "5",
        "occurrenceAt": NOW.isoformat(),
        "skipped": 0,
    }


def test_event_data_caps_skipped() -> None:
    reminder = daily(NOW)
    outcome = reminder.fire(
        NOW, RecurrenceWindow(latest_due=NOW, skipped=50_000, next_after_now=NOW + HOUR)
    )
    data = outcome.as_event_data(1)
    assert data["skipped"] == 10_000
    assert data["kind"] == "scheduled"
    assert data["lateSeconds"] == 0
    assert datetime.fromisoformat(str(data["occurrenceAt"])) == NOW.astimezone(UTC)
