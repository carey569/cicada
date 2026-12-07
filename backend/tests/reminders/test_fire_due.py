"""FireDueReminders：推送内容、迟到说明、错过与汇总、停机后的重复提醒、补投、去重（内存仓储 + 假时钟）。"""

from datetime import timedelta

import pytest

from cicada.reminders.app.create_reminder import CreateReminder, CreateReminderCommand
from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.domain.model import DeliveryStatus, ReminderFire, ReminderStatus
from tests.reminders.fakes import NOW, Env


@pytest.fixture
def env() -> Env:
    return Env()


async def create(env: Env, minutes: float = 0, **kw: object) -> int:
    values: dict[str, object] = {
        "title": "给妈妈打电话",
        "fire_at": NOW + timedelta(minutes=minutes),
    }
    values.update(kw)
    view = await CreateReminder(env.factory, env.clock, env.recurrence, env.preferences)(
        CreateReminderCommand(**values)  # type: ignore[arg-type]
    )
    return view.id


def fire_due(env: Env, batch_size: int = 50) -> FireDueReminders:
    return FireDueReminders(env.factory, env.recurrence, env.notifier, batch_size=batch_size)


async def test_push_content_and_delivery_status(env: Env) -> None:
    rid = await create(env, 0, source="capture", source_record_id=123)
    report = await fire_due(env)(NOW + timedelta(minutes=1))
    assert (report.fired, report.missed, report.delivered) == (1, 0, 1)
    [push] = env.notifier.sent
    fire = next(iter(env.uow.reminders.fires.values()))
    assert push.title == "提醒：给妈妈打电话"
    assert push.body == "10:00 · 来自记录 #123"  # 迟到 1 分钟不注明
    assert (push.url, push.tag, push.kind) == (f"/reminders/{rid}", f"reminder-{rid}", "reminder")
    assert (push.reminder_id, push.fire_id) == (str(rid), str(fire.id))
    assert [(a.action, a.title) for a in push.actions] == [
        ("complete", "完成"),
        ("snooze-10m", "10 分钟后"),
    ]
    assert (push.ttl_seconds, push.urgency) == (86400, "high")
    assert fire.delivery_status is DeliveryStatus.SENT
    assert fire.delivered == 1
    assert env.uow.event_data("reminders.reminder.fired") == [
        {
            "fireId": str(fire.id),
            "occurrenceAt": NOW.isoformat(),
            "skipped": 0,
            "kind": "scheduled",
            "lateSeconds": 60,
        }
    ]
    assert env.uow.reminders.reminders[rid].status is ReminderStatus.FIRED


async def test_no_device_marks_fire_failed_but_reminder_fired(env: Env) -> None:
    env.notifier.delivered = 0
    rid = await create(env)
    await fire_due(env)(NOW)
    fire = next(iter(env.uow.reminders.fires.values()))
    assert fire.delivery_status is DeliveryStatus.FAILED
    assert env.uow.reminders.reminders[rid].status is ReminderStatus.FIRED


async def test_three_hours_late_says_so(env: Env) -> None:
    await create(env)
    await fire_due(env)(NOW + timedelta(hours=3))
    assert env.notifier.sent[0].body == "10:00 · 迟到 3 小时 0 分钟"


async def test_25_hours_late_is_missed_with_summary(env: Env) -> None:
    rid = await create(env)
    await create(env, 1)
    report = await fire_due(env)(NOW + timedelta(hours=25))
    assert (report.fired, report.missed) == (0, 2)
    assert env.notifier.reminder_pushes() == []
    [summary] = env.notifier.sent
    assert summary.kind == "reminder-missed"
    assert summary.title == "停机期间错过了 2 个提醒"
    assert (summary.url, summary.tag, summary.actions) == (
        "/reminders?group=attention",
        "reminder-missed",
        (),
    )
    assert env.uow.reminders.reminders[rid].status is ReminderStatus.MISSED
    statuses = {f.delivery_status for f in env.uow.reminders.fires.values()}
    assert statuses == {DeliveryStatus.SKIPPED}
    assert len(env.uow.event_data("reminders.reminder.missed")) == 2


async def test_hourly_reminder_after_three_days_down(env: Env) -> None:
    rid = await create(env, 0, rrule="FREQ=HOURLY")
    now = NOW + timedelta(days=3, minutes=20)
    report = await fire_due(env)(now)
    assert report.fired == 1
    fires = list(env.uow.reminders.fires.values())
    assert len(fires) == 1
    assert fires[0].occurrence_at == NOW + timedelta(days=3)
    assert fires[0].skipped_count == 72
    assert fires[0].late_seconds == 20 * 60
    reminder = env.uow.reminders.reminders[rid]
    assert reminder.status is ReminderStatus.ACTIVE
    assert reminder.due_at == reminder.next_fire_at == NOW + timedelta(days=3, hours=1)
    assert "迟到 20 分钟 · 每小时" in env.notifier.sent[0].body
    # 同一时刻再跑一轮什么都不做
    again = await fire_due(env)(now)
    assert again.fired == 0
    assert len(env.uow.reminders.fires) == 1


async def test_recurring_snooze_voided_by_new_occurrence(env: Env) -> None:
    rid = await create(env, 0, rrule="FREQ=DAILY")
    await fire_due(env)(NOW)
    reminder = env.uow.reminders.reminders[rid]
    reminder.snooze(NOW + timedelta(days=2), NOW + timedelta(minutes=1), NOW)
    await env.uow.reminders.save(reminder)
    await fire_due(env)(NOW + timedelta(days=1))
    reminder = env.uow.reminders.reminders[rid]
    assert reminder.snooze_until is None
    assert reminder.next_fire_at == NOW + timedelta(days=2)


async def test_batches_until_everything_is_due(env: Env) -> None:
    for i in range(7):
        await create(env, i)
    report = await fire_due(env, batch_size=3)(NOW + timedelta(minutes=10))
    assert report.fired == 7
    assert len(env.notifier.sent) == 7


async def test_duplicate_scheduled_fire_is_not_pushed(env: Env) -> None:
    rid = await create(env)
    env.uow.reminders.duplicate_next_fire = True
    report = await fire_due(env)(NOW)
    assert report.duplicates == 1
    assert report.fired == 0
    assert env.notifier.sent == []
    assert env.uow.reminders.reminders[rid].status is ReminderStatus.FIRED  # 状态照样推进


async def test_crash_before_delivery_is_redelivered(env: Env) -> None:
    rid = await create(env)
    env.notifier.fail_with = RuntimeError("进程崩溃")
    with pytest.raises(RuntimeError):
        await fire_due(env)(NOW)
    fire = next(iter(env.uow.reminders.fires.values()))
    assert fire.delivery_status is DeliveryStatus.PENDING
    env.notifier.fail_with = None

    soon = await fire_due(env)(NOW + timedelta(minutes=1))
    assert soon.redelivered == 0  # 2 分钟内不补投（可能还在投递）
    report = await fire_due(env)(NOW + timedelta(minutes=3))
    assert report.redelivered == 1
    assert [p.fire_id for p in env.notifier.sent] == [str(fire.id)]
    assert env.uow.reminders.fires[fire.id or 0].delivery_status is DeliveryStatus.SENT
    assert env.uow.reminders.reminders[rid].status is ReminderStatus.FIRED


async def test_stale_or_cancelled_pending_fires_are_given_up(env: Env) -> None:
    old = await create(env)
    cancelled = await create(env, 1)
    env.notifier.fail_with = RuntimeError("崩溃")
    with pytest.raises(RuntimeError):
        await fire_due(env)(NOW + timedelta(minutes=1))
    env.notifier.fail_with = None
    reminder = env.uow.reminders.reminders[cancelled]
    reminder.cancel(NOW + timedelta(minutes=2))
    await env.uow.reminders.save(reminder)

    report = await fire_due(env)(NOW + timedelta(hours=1))
    stale_fire = next(f for f in env.uow.reminders.fires.values() if f.reminder_id == old)
    report2 = await fire_due(env)(NOW + timedelta(hours=26))
    assert report.redelivered == 1  # 只补投了没取消的那条
    assert report2.redelivered == 0
    statuses = {f.reminder_id: f.delivery_status for f in env.uow.reminders.fires.values()}
    assert statuses[cancelled] is DeliveryStatus.FAILED
    assert statuses[old] is DeliveryStatus.SENT
    assert isinstance(stale_fire, ReminderFire)


async def test_pending_older_than_24h_is_not_redelivered(env: Env) -> None:
    await create(env)
    env.notifier.fail_with = RuntimeError("崩溃")
    with pytest.raises(RuntimeError):
        await fire_due(env)(NOW)
    env.notifier.fail_with = None
    report = await fire_due(env)(NOW + timedelta(hours=25))
    assert report.redelivered == 0
    assert env.notifier.sent == []
    fire = next(iter(env.uow.reminders.fires.values()))
    assert fire.delivery_status is DeliveryStatus.FAILED
