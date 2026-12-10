"""reminders 测试用的替身：内存版仓储和 UnitOfWork、假的通知发送、用户偏好。"""

import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from cicada.reminders.adapters.rrule import DateutilRecurrenceCalculator
from cicada.reminders.app.ports import DeliveryReport, Notification, ReminderQuery
from cicada.reminders.domain.errors import ReminderNotFoundError
from cicada.reminders.domain.model import (
    FireId,
    FireKind,
    Reminder,
    ReminderFire,
    ReminderId,
    ReminderStatus,
)
from tests.fakes import FakeClock, InMemoryUnitOfWork

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
"""北京时间 2026-12-07 10:00。"""


class InMemoryReminderRepository:
    """实现 ``ReminderRepository``（存取深拷贝；列表只支持按状态和来源记录过滤）。"""

    def __init__(self) -> None:
        self.reminders: dict[int, Reminder] = {}
        self.fires: dict[int, ReminderFire] = {}
        self._next_id = 1
        self._next_fire_id = 1
        self.duplicate_next_fire = False

    async def add(self, reminder: Reminder) -> Reminder:
        stored = copy.deepcopy(reminder)
        stored.id = self._next_id
        self._next_id += 1
        self.reminders[stored.id] = stored
        return copy.deepcopy(stored)

    async def get(self, reminder_id: ReminderId, *, for_update: bool = False) -> Reminder:
        if reminder_id not in self.reminders:
            raise ReminderNotFoundError(reminder_id)
        return copy.deepcopy(self.reminders[reminder_id])

    async def save(self, reminder: Reminder) -> None:
        assert reminder.id is not None
        self.reminders[reminder.id] = copy.deepcopy(reminder)

    async def query(self, query: ReminderQuery) -> tuple[list[Reminder], int]:
        items = [
            copy.deepcopy(r)
            for _, r in sorted(self.reminders.items())
            if (not query.statuses or r.status in query.statuses)
            and (query.source_record_id is None or r.source_record_id == query.source_record_id)
        ]
        start = (query.page - 1) * query.page_size
        return items[start : start + query.page_size], len(items)

    async def list_cancellable_for_record(self, record_id: int) -> list[Reminder]:
        return [
            copy.deepcopy(r)
            for r in self.reminders.values()
            if r.source_record_id == record_id
            and r.status is ReminderStatus.ACTIVE
            and r.fire_count == 0
        ]

    async def claim_due(self, now: datetime, limit: int) -> list[Reminder]:
        due = [
            r
            for r in self.reminders.values()
            if r.status is ReminderStatus.ACTIVE
            and r.next_fire_at is not None
            and r.next_fire_at <= now
        ]
        due.sort(key=lambda r: (r.next_fire_at, r.id))
        return [copy.deepcopy(r) for r in due[:limit]]

    async def next_fire_at(self) -> datetime | None:
        times = [
            r.next_fire_at
            for r in self.reminders.values()
            if r.status is ReminderStatus.ACTIVE and r.next_fire_at is not None
        ]
        return min(times, default=None)

    async def add_fire(self, fire: ReminderFire) -> ReminderFire | None:
        duplicate = self.duplicate_next_fire or (
            fire.kind in (FireKind.SCHEDULED, FireKind.ADVANCE)
            and any(
                f.kind is fire.kind
                and f.reminder_id == fire.reminder_id
                and f.occurrence_at == fire.occurrence_at
                and f.lead_seconds == fire.lead_seconds
                for f in self.fires.values()
            )
        )
        if duplicate:
            self.duplicate_next_fire = False
            return None
        stored = copy.deepcopy(fire)
        stored.id = self._next_fire_id
        self._next_fire_id += 1
        self.fires[stored.id] = stored
        return copy.deepcopy(stored)

    async def get_fire(self, fire_id: FireId, *, for_update: bool = False) -> ReminderFire | None:
        fire = self.fires.get(fire_id)
        return None if fire is None else copy.deepcopy(fire)

    async def latest_unacked_fire(
        self, reminder_id: ReminderId, since: datetime
    ) -> ReminderFire | None:
        candidates = [
            f
            for f in self.fires.values()
            if f.reminder_id == reminder_id and f.fired_at >= since and f.ack_action is None
        ]
        if not candidates:
            return None
        return copy.deepcopy(max(candidates, key=lambda f: (f.fired_at, f.id or 0)))

    async def recent_fires(self, reminder_id: ReminderId, limit: int) -> list[ReminderFire]:
        fires = [f for f in self.fires.values() if f.reminder_id == reminder_id]
        fires.sort(key=lambda f: (f.fired_at, f.id or 0), reverse=True)
        return [copy.deepcopy(f) for f in fires[:limit]]

    async def save_fire(self, fire: ReminderFire) -> None:
        assert fire.id is not None
        self.fires[fire.id] = copy.deepcopy(fire)

    async def claim_stale_pending_fires(
        self, older_than: datetime, limit: int
    ) -> list[ReminderFire]:
        stale = [
            f
            for f in self.fires.values()
            if f.delivery_status.value == "pending"
            and (f.delivery_attempted_at is None or f.delivery_attempted_at < older_than)
        ]
        stale.sort(key=lambda f: (f.fired_at, f.id or 0))
        return [copy.deepcopy(f) for f in stale[:limit]]


class MemoryRemindersUow(InMemoryUnitOfWork):
    """挂上内存版提醒仓储。"""

    def __init__(self) -> None:
        super().__init__()
        self.reminders = InMemoryReminderRepository()

    def event_types(self) -> list[str]:
        return [e.type for e in self.events.events]

    def event_data(self, type_: str) -> list[dict[str, object]]:
        return [dict(e.data) for e in self.events.events if e.type == type_]


@dataclass
class FakeNotifier:
    """记下发出的通知；``delivered`` 决定每次送达几台设备。"""

    delivered: int = 1
    failed: int = 0
    sent: list[Notification] = field(default_factory=list)
    fail_with: Exception | None = None

    async def notify(self, notification: Notification) -> DeliveryReport:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append(notification)
        return DeliveryReport(delivered=self.delivered, failed=self.failed, removed=0)

    def reminder_pushes(self) -> list[Notification]:
        return [n for n in self.sent if n.kind == "reminder"]


class FakePreferences:
    """用户偏好：固定时区。"""

    def __init__(self, timezone: str = "Asia/Shanghai") -> None:
        self.timezone = timezone

    async def timezone_name(self) -> str:
        return self.timezone


@dataclass
class Env:
    """用例测试的组装：内存 UoW、假时钟、真实的 dateutil 计算、假的通知。"""

    uow: MemoryRemindersUow = field(default_factory=MemoryRemindersUow)
    clock: FakeClock = field(default_factory=lambda: FakeClock(NOW))
    recurrence: DateutilRecurrenceCalculator = field(default_factory=DateutilRecurrenceCalculator)
    notifier: FakeNotifier = field(default_factory=FakeNotifier)
    preferences: FakePreferences = field(default_factory=FakePreferences)

    def factory(self) -> MemoryRemindersUow:
        return self.uow

    def advance(self, **kwargs: float) -> datetime:
        self.clock.advance(timedelta(**kwargs))
        return self.clock.now()
