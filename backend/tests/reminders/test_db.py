"""真实 PostgreSQL：仓储、约束、SKIP LOCKED 不重复推送、唤醒触发器、崩溃后补投、截止时间来源、worker 集成。"""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import sqlalchemy.exc
from sqlalchemy import text

from cicada.notifications.adapters.db.uow import NotificationsUnitOfWork
from cicada.notifications.domain.model import PushSubscription
from cicada.notifications.module import NotificationsSettings
from cicada.notifications.module import make_builder as notifications_builder
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.settings_store import SettingsStore
from cicada.reminders.adapters.db.uow import RemindersUnitOfWork
from cicada.reminders.adapters.rrule import DateutilRecurrenceCalculator
from cicada.reminders.adapters.worker import RemindersSource
from cicada.reminders.app.cancel_reminders_for_record import CancelRemindersForRecord
from cicada.reminders.app.create_reminder import CreateReminder, CreateReminderCommand
from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.app.list_reminders import ListReminders
from cicada.reminders.app.next_due_time import NextDueTime
from cicada.reminders.app.ports import ReminderQuery
from cicada.reminders.domain.model import (
    DeliveryStatus,
    FireKind,
    ReminderFire,
    ReminderStatus,
)
from cicada.reminders.module import make_builder as reminders_builder
from cicada.worker import create_worker
from tests.fakes import FakeClock
from tests.notifications.fakes import FakePushSender, FakeSleep, browser_keys, public_resolver
from tests.platform.test_wakeup import running, wait_for
from tests.reminders.fakes import NOW, FakeNotifier


class Db:
    def __init__(self, database: Database) -> None:
        self.database = database
        self.clock = FakeClock(NOW)
        self.recurrence = DateutilRecurrenceCalculator()
        self.notifier = FakeNotifier()
        self.create = CreateReminder(
            self.uow, self.clock, self.recurrence, SettingsStore(database.session_factory)
        )

    def uow(self) -> RemindersUnitOfWork:
        return RemindersUnitOfWork(self.database.session_factory)

    def fire_due(self, notifier: FakeNotifier | None = None) -> FireDueReminders:
        return FireDueReminders(self.uow, self.recurrence, notifier or self.notifier)

    async def new(self, minutes: float = 0, **kw: object) -> int:
        values: dict[str, object] = {"title": "提醒", "fire_at": NOW + timedelta(minutes=minutes)}
        values.update(kw)
        return (await self.create(CreateReminderCommand(**values))).id  # type: ignore[arg-type]

    async def scalar(self, sql: str, **params: object) -> object:
        async with self.database.session_factory() as session:
            return (await session.execute(text(sql), params)).scalar()


@pytest.fixture
def db(database: Database) -> Db:
    return Db(database)


async def test_repository_round_trip_and_groups(db: Db) -> None:
    single = await db.new(60, note="备注", source="capture", source_record_id=5)
    recurring = await db.new(120, rrule="FREQ=WEEKLY;BYDAY=MO,WE")
    fired = await db.new(0)
    done = await db.new(240)
    await db.fire_due()(NOW + timedelta(seconds=1))
    async with db.uow() as uow:
        reminder = await uow.reminders.get(done, for_update=True)
        reminder.complete(NOW + timedelta(seconds=2))
        await uow.reminders.save(reminder)
        await uow.commit()

    async with db.uow() as uow:
        loaded = await uow.reminders.get(single)
        assert (loaded.note, loaded.source, loaded.source_record_id) == ("备注", "capture", 5)
        assert loaded.created_at == NOW
        assert loaded.timezone == "Asia/Shanghai"
        assert (await uow.reminders.get(fired)).status is ReminderStatus.FIRED

    list_reminders = ListReminders(db.uow)

    async def ids(**kw: object) -> list[int]:
        page = await list_reminders(ReminderQuery(**kw))  # type: ignore[arg-type]
        return [v.id for v in page.items]

    assert await ids(group="upcoming") == [single]
    assert await ids(group="recurring") == [recurring]
    assert await ids(group="attention") == [fired]
    assert await ids(group="history") == [done]
    assert await ids(statuses=(ReminderStatus.ACTIVE,)) == [single, recurring]
    assert await ids(source_record_id=5) == [single]
    assert await ids(due_from=NOW + timedelta(minutes=30), due_to=NOW + timedelta(minutes=90)) == [
        single
    ]
    page = await list_reminders(ReminderQuery(page=2, page_size=2))
    assert page.total == 4
    assert len(page.items) == 2


async def test_check_constraint_rejects_inconsistent_rows(db: Db) -> None:
    with pytest.raises(sqlalchemy.exc.IntegrityError, match="reminders_next_fire_iff_active"):
        async with db.database.transaction() as session:
            await session.execute(
                text(
                    "INSERT INTO reminders (title, status, timezone, anchor_at, source, next_fire_at) "
                    "VALUES ('x', 'done', 'UTC', now(), 'manual', now())"
                )
            )
    with pytest.raises(sqlalchemy.exc.IntegrityError, match="reminders_snooze_pair"):
        async with db.database.transaction() as session:
            await session.execute(
                text(
                    "INSERT INTO reminders (title, status, timezone, anchor_at, source, due_at, "
                    "next_fire_at, snooze_until) VALUES ('x', 'active', 'UTC', now(), 'manual', "
                    "now(), now(), now())"
                )
            )


async def test_duplicate_scheduled_fire_returns_none(db: Db) -> None:
    rid = await db.new(0)
    fire = ReminderFire(
        id=None,
        reminder_id=rid,
        kind=FireKind.SCHEDULED,
        occurrence_at=NOW,
        fired_at=NOW,
        late_seconds=0,
        skipped_count=0,
        delivery_status=DeliveryStatus.PENDING,
    )
    async with db.uow() as uow:
        assert await uow.reminders.add_fire(fire) is not None
        assert await uow.reminders.add_fire(fire) is None
        snoozed = ReminderFire(**{**fire.__dict__, "kind": FireKind.SNOOZED})
        assert await uow.reminders.add_fire(snoozed) is not None  # 只有计划触发唯一
        await uow.commit()


async def test_concurrent_workers_push_each_reminder_once(db: Db) -> None:
    ids = [await db.new(i / 10) for i in range(30)]
    notifiers = [FakeNotifier(), FakeNotifier()]
    now = NOW + timedelta(minutes=5)
    reports = await asyncio.gather(*(db.fire_due(n)(now) for n in notifiers))
    pushed = [p.reminder_id for n in notifiers for p in n.sent]
    assert sorted(pushed, key=int) == [str(i) for i in ids]
    assert sum(r.fired for r in reports) == 30
    count = await db.scalar("SELECT count(*) FROM reminder_fires WHERE kind = 'scheduled'")
    assert count == 30
    assert await db.scalar("SELECT count(*) FROM reminders WHERE status = 'fired'") == 30


async def test_crash_between_commit_and_push_is_redelivered(db: Db) -> None:
    rid = await db.new(0)
    crashing = FakeNotifier(fail_with=RuntimeError("进程崩溃"))
    with pytest.raises(RuntimeError):
        await db.fire_due(crashing)(NOW)
    assert await db.scalar("SELECT delivery_status FROM reminder_fires") == "pending"
    assert await db.fire_due()(NOW + timedelta(minutes=1)) is not None
    assert db.notifier.sent == []  # 2 分钟内不补投
    report = await db.fire_due()(NOW + timedelta(minutes=3))
    assert report.redelivered == 1
    assert [p.reminder_id for p in db.notifier.sent] == [str(rid)]
    assert await db.scalar("SELECT delivery_status FROM reminder_fires") == "sent"
    assert await db.scalar("SELECT delivered FROM reminder_fires") == 1


async def test_next_due_time_and_deadline_source(db: Db) -> None:
    source = RemindersSource(db.fire_due(), NextDueTime(db.uow))
    assert await source.next_deadline() is None
    later = await db.new(60)
    await db.new(30, rrule="FREQ=DAILY")
    assert await source.next_deadline() == NOW + timedelta(minutes=30)
    await source.run_due(NOW + timedelta(minutes=31))
    assert [p.reminder_id for p in db.notifier.sent] != [str(later)]
    assert await source.next_deadline() == NOW + timedelta(minutes=60)
    await source.run_due(NOW + timedelta(minutes=61))
    assert await source.next_deadline() == NOW + timedelta(days=1, minutes=30)


async def test_cancel_for_record(db: Db) -> None:
    keep = await db.new(0, source="capture", source_record_id=9)
    await db.fire_due()(NOW)
    pending = await db.new(60, source="capture", source_record_id=9)
    assert await CancelRemindersForRecord(db.uow, db.clock)(9) == 1
    async with db.uow() as uow:
        assert (await uow.reminders.get(pending)).status is ReminderStatus.CANCELLED
        assert (await uow.reminders.get(keep)).status is ReminderStatus.FIRED


@pytest.fixture
async def listener(settings: Settings) -> AsyncIterator[asyncio.Queue[str]]:
    queue: asyncio.Queue[str] = asyncio.Queue()
    conn = await asyncpg.connect(settings.asyncpg_dsn)
    await conn.add_listener("cicada_wakeup", lambda *args: queue.put_nowait(str(args[3])))
    try:
        yield queue
    finally:
        await conn.close()


async def expect(queue: asyncio.Queue[str], notified: bool) -> None:
    try:
        payload = await asyncio.wait_for(queue.get(), 0.5)
    except TimeoutError:
        assert not notified, "应该收到唤醒通知"
        return
    assert notified, f"不应该收到唤醒通知: {payload}"
    assert payload == "reminders"
    while not queue.empty():
        queue.get_nowait()


async def test_wakeup_trigger(db: Db, listener: asyncio.Queue[str]) -> None:
    rid = await db.new(60)
    await expect(listener, True)  # INSERT
    async with db.uow() as uow:
        reminder = await uow.reminders.get(rid, for_update=True)
        reminder.rename("只改标题", NOW)
        await uow.reminders.save(reminder)
        await uow.commit()
    await expect(listener, False)
    async with db.uow() as uow:
        reminder = await uow.reminders.get(rid, for_update=True)
        reminder.reschedule(
            anchor_at=NOW + timedelta(hours=2),
            rrule=None,
            timezone="Asia/Shanghai",
            first_due=None,
            now=NOW,
        )
        await uow.reminders.save(reminder)
        await uow.commit()
    await expect(listener, True)  # next_fire_at
    async with db.uow() as uow:
        reminder = await uow.reminders.get(rid, for_update=True)
        reminder.cancel(NOW)
        await uow.reminders.save(reminder)
        await uow.commit()
    await expect(listener, True)  # status
    async with db.database.transaction() as session:
        await session.execute(text("DELETE FROM reminders WHERE id = :id"), {"id": rid})
    await expect(listener, True)  # DELETE


async def test_worker_pushes_at_deadline(settings: Settings, database: Database) -> None:
    """完整组装：worker 睡到提醒的 next_fire_at，经 notifications 推送到（假的）推送服务。"""
    sender = FakePushSender()
    builders = [
        notifications_builder(
            settings=NotificationsSettings(_env_file=None, vapid_subject="mailto:me@example.com"),  # type: ignore[call-arg]
            sender=sender,
            resolver=public_resolver(),
            sleep=FakeSleep(),
        ),
        reminders_builder(),
    ]
    p256dh, auth = browser_keys()
    async with NotificationsUnitOfWork(database.session_factory) as uow:
        await uow.subscriptions.add(
            PushSubscription.new(
                endpoint="https://push.example.com/w",
                p256dh=p256dh,
                auth=auth,
                expiration_time=None,
                user_agent=None,
                device_label="测试机",
                now=datetime.now(UTC),
            )
        )
        await uow.commit()

    worker = create_worker(settings, builders=builders)
    async with running(worker):
        create = CreateReminder(
            lambda: RemindersUnitOfWork(database.session_factory),
            _SystemClock(),
            DateutilRecurrenceCalculator(),
            SettingsStore(database.session_factory),
        )
        fire_at = datetime.now(UTC) + timedelta(seconds=1)
        view = await create(CreateReminderCommand(title="worker 测试", fire_at=fire_at))
        await wait_for(lambda: len(sender.sent) == 1, timeout=10)
        assert datetime.now(UTC) >= fire_at
    payload = json.loads(sender.sent[0].payload)
    assert payload["data"]["kind"] == "reminder"
    assert payload["data"]["reminderId"] == str(view.id)
    assert payload["tag"] == f"reminder-{view.id}"
    assert sender.sent[0].urgency == "high"
    assert sender.sent[0].ttl == 86400


class _SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


async def test_advance_round_trip_fire_and_dedupe(db: Db) -> None:
    rid = await db.new(3 * 24 * 60, advance=(timedelta(days=1), timedelta(hours=2)))
    async with db.uow() as uow:
        loaded = await uow.reminders.get(rid)
        assert loaded.advance == (timedelta(days=1), timedelta(hours=2))
        assert loaded.notice_at == NOW + timedelta(days=2)
        assert loaded.next_fire_at == NOW + timedelta(days=2)
    assert await db.scalar("SELECT advance_minutes FROM reminders WHERE id = :i", i=rid) == [
        1440,
        120,
    ]
    report = await db.fire_due()(NOW + timedelta(days=2, seconds=5))
    assert report.fired == 1
    kind = await db.scalar("SELECT kind || ':' || lead_seconds FROM reminder_fires")
    assert kind == "advance:86400"
    async with db.uow() as uow:
        assert (await uow.reminders.get(rid)).notice_at == NOW + timedelta(days=3, hours=-2)
        duplicate = ReminderFire(
            id=None,
            reminder_id=rid,
            kind=FireKind.ADVANCE,
            occurrence_at=NOW + timedelta(days=3),
            fired_at=NOW,
            late_seconds=0,
            skipped_count=0,
            delivery_status=DeliveryStatus.PENDING,
            lead_seconds=86400,
        )
        assert await uow.reminders.add_fire(duplicate) is None
    with pytest.raises(sqlalchemy.exc.IntegrityError, match="reminders_notice_only_active"):
        async with db.database.transaction() as session:
            await session.execute(
                text("UPDATE reminders SET status = 'done', next_fire_at = NULL WHERE id = :i"),
                {"i": rid},
            )
