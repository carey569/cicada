"""提前提醒：生日前 30 天、7 天各提醒一次；单次提醒的提前提醒；停机、过期、推迟、完成；修改提前量。"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cicada.platform.durations import format_duration, parse_duration
from cicada.reminders.app.complete_reminder import CompleteReminder, CompleteReminderCommand
from cicada.reminders.app.create_reminder import CreateReminder, CreateReminderCommand
from cicada.reminders.app.fire_due_reminders import FireDueReminders, FireReport
from cicada.reminders.app.get_reminder import GetReminder
from cicada.reminders.app.snooze_reminder import SnoozeReminder, SnoozeReminderCommand
from cicada.reminders.app.update_reminder import UpdateReminder, UpdateReminderCommand
from cicada.reminders.app.views import ReminderView
from cicada.reminders.domain.advance_label import describe_advance, describe_lead
from cicada.reminders.domain.errors import InvalidReminderError, ReminderNotActiveError
from cicada.reminders.domain.model import FireKind, ReminderStatus, normalize_advance
from tests.reminders.fakes import NOW, Env

SH = ZoneInfo("Asia/Shanghai")
WIFE = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=28"
DAY = timedelta(days=1)


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=SH).astimezone(UTC)


class Cases:
    def __init__(self) -> None:
        self.env = env = Env()
        self.create = CreateReminder(env.factory, env.clock, env.recurrence, env.preferences)
        self.update = UpdateReminder(env.factory, env.clock, env.recurrence)
        self.snooze = SnoozeReminder(env.factory, env.clock)
        self.complete = CompleteReminder(env.factory, env.clock)
        self.get = GetReminder(env.factory)

    async def new(self, **kw: object) -> ReminderView:
        values: dict[str, object] = {"title": "老婆生日", "fire_at": NOW}
        values.update(kw)
        return await self.create(CreateReminderCommand(**values))  # type: ignore[arg-type]

    async def run(self, at: datetime) -> FireReport:
        self.env.clock.set(at)
        return await FireDueReminders(self.env.factory, self.env.recurrence, self.env.notifier)(at)

    async def view(self, reminder_id: int) -> ReminderView:
        return (await self.get(reminder_id)).reminder

    def fires(self) -> list[tuple[FireKind, int, str]]:
        return [
            (f.kind, f.lead_seconds, f.delivery_status.value)
            for f in sorted(self.env.uow.reminders.fires.values(), key=lambda f: f.id or 0)
        ]


@pytest.fixture
def cases() -> Cases:
    return Cases()


async def test_lunar_birthday_with_month_and_week_notices(cases: Cases) -> None:
    view = await cases.new(
        fire_at=local(2026, 12, 7, 8, 0), rrule=WIFE, advance=(timedelta(days=7), 30 * DAY)
    )
    # 农历十一月廿八是 2027-01-05；提前 30 天（12-06）已经过了，不补发；提前 7 天是 12-29
    assert view.next_fire_at == local(2027, 1, 5, 8, 0)
    assert view.next_notice_at == local(2026, 12, 29, 8, 0)
    assert view.advance == (30 * DAY, 7 * DAY)
    assert view.advance_label == "提前 30 天、1 周"
    assert cases.env.uow.event_data("reminders.reminder.created")[0]["advanceMinutes"] == [
        43200,
        10080,
    ]

    report = await cases.run(local(2026, 12, 29, 8, 0, 20))
    assert report.fired == 1
    [push] = cases.env.notifier.sent
    assert push.title == "还有 1 周：老婆生日"
    assert push.body.startswith("1 月 5 日 周二 08:00 · 每年农历十一月廿八 08:00")
    assert push.actions == ()
    after = await cases.view(view.id)
    assert after.status == "active"
    assert after.next_notice_at is None
    assert after.next_fire_at == local(2027, 1, 5, 8, 0)
    data = cases.env.uow.event_data("reminders.reminder.fired")[0]
    assert (data["kind"], data["leadSeconds"]) == ("advance", 7 * 86400)

    await cases.run(local(2027, 1, 5, 8, 0, 20))
    assert cases.env.notifier.sent[-1].title == "提醒：老婆生日"
    after = await cases.view(view.id)
    # 下一年农历十一月廿八是 2027-12-25：提前 30 天、7 天都在未来
    assert after.next_fire_at == local(2027, 12, 25, 8, 0)
    assert after.next_notice_at == local(2027, 11, 25, 8, 0)
    assert cases.fires() == [
        (FireKind.ADVANCE, 7 * 86400, "sent"),
        (FireKind.SCHEDULED, 0, "sent"),
    ]


async def test_single_reminder_notice_then_complete_early(cases: Cases) -> None:
    view = await cases.new(title="交房租", fire_at=NOW + 3 * DAY, advance=(timedelta(hours=2),))
    assert view.next_notice_at == NOW + 3 * DAY - timedelta(hours=2)
    await cases.run(NOW + 3 * DAY - timedelta(hours=2) + timedelta(seconds=5))
    assert cases.env.notifier.sent[-1].title == "还有 2 小时：交房租"
    assert (await cases.view(view.id)).status == "active"  # 提前提醒不改状态

    fire_id = next(iter(cases.env.uow.reminders.fires))
    with pytest.raises(ReminderNotActiveError, match="提前提醒不能推迟"):
        await cases.snooze(SnoozeReminderCommand(view.id, "10m", fire_id=fire_id))
    done = await cases.complete(CompleteReminderCommand(view.id, fire_id=fire_id))
    assert done.status == "done"  # 提前做完了：正式那次不再提醒
    assert done.next_notice_at is None
    report = await cases.run(NOW + 4 * DAY)
    assert report.fired == 0


async def test_downtime_sends_only_latest_notice(cases: Cases) -> None:
    view = await cases.new(fire_at=NOW + 10 * DAY, advance=(9 * DAY, 8 * DAY))
    report = await cases.run(NOW + 2 * DAY + timedelta(hours=1))
    assert report.fired == 1
    fire = next(iter(cases.env.uow.reminders.fires.values()))
    assert (fire.kind, fire.lead_seconds, fire.skipped_count) == (FireKind.ADVANCE, 8 * 86400, 1)
    assert (await cases.view(view.id)).next_notice_at is None


async def test_stale_notice_is_skipped_quietly(cases: Cases) -> None:
    await cases.new(fire_at=NOW + 10 * DAY, advance=(8 * DAY,))
    report = await cases.run(NOW + 3 * DAY + timedelta(hours=1))  # 迟到 25 小时
    assert (report.fired, report.missed) == (0, 0)
    assert cases.env.notifier.sent == []  # 没有「错过了 N 个提醒」的汇总
    assert cases.fires() == [(FireKind.ADVANCE, 8 * 86400, "skipped")]


async def test_main_time_reached_first_skips_notice(cases: Cases) -> None:
    await cases.new(fire_at=NOW + DAY, advance=(timedelta(hours=1),))
    await cases.run(NOW + DAY + timedelta(minutes=1))
    assert cases.fires() == [(FireKind.SCHEDULED, 0, "sent")]


async def test_recurring_snooze_before_notice_is_handled_first(cases: Cases) -> None:
    view = await cases.new(fire_at=NOW, rrule="FREQ=DAILY", advance=(timedelta(hours=1),))
    await cases.run(NOW + timedelta(seconds=10))  # 今天 10:00 那次
    fire_id = max(cases.env.uow.reminders.fires)
    await cases.snooze(SnoozeReminderCommand(view.id, "custom", NOW + timedelta(hours=22), fire_id))
    # 明天 09:00 是提前提醒，比推迟的 08:00（UTC 00:00）晚：先推推迟的那次
    await cases.run(NOW + timedelta(hours=22, seconds=5))
    await cases.run(NOW + timedelta(hours=23, seconds=5))
    assert [k for k, _, _ in cases.fires()] == [
        FireKind.SCHEDULED,
        FireKind.SNOOZED,
        FireKind.ADVANCE,
    ]


async def test_update_advance(cases: Cases) -> None:
    view = await cases.new(fire_at=NOW + 3 * DAY)
    changed = await cases.update(UpdateReminderCommand(view.id, advance=(DAY,)))
    assert changed.next_notice_at == NOW + 2 * DAY
    assert changed.advance_label == "提前 1 天"
    assert cases.env.uow.event_data("reminders.reminder.updated")[-1] == {"fields": ["advance"]}
    same = await cases.update(UpdateReminderCommand(view.id, advance=(DAY, DAY)))
    assert same.next_notice_at == NOW + 2 * DAY
    assert len(cases.env.uow.event_data("reminders.reminder.updated")) == 1  # 没变化不写事件
    cleared = await cases.update(UpdateReminderCommand(view.id, advance=()))
    assert (cleared.advance, cleared.next_notice_at) == ((), None)
    moved = await cases.update(
        UpdateReminderCommand(view.id, fire_at=NOW + 5 * DAY, advance=(2 * DAY,))
    )
    assert moved.next_notice_at == NOW + 3 * DAY


async def test_lunar_anchor_after_the_real_date_is_pulled_back(cases: Cases) -> None:
    # 模型把农历十一月廿八算成了 2027-01-06（晚了一天）：日期以规则为准，今年那次不会被跳过
    view = await cases.new(fire_at=local(2027, 1, 6, 8, 0), rrule=WIFE)
    assert view.next_fire_at == local(2027, 1, 5, 8, 0)
    assert view.fire_at == local(2026, 12, 7, 8, 0)  # 今天的同一钟点
    title_only = await cases.update(UpdateReminderCommand(view.id, title="老婆的生日"))
    assert title_only.fire_at == view.fire_at
    assert cases.env.uow.event_data("reminders.reminder.updated")[-1] == {"fields": ["title"]}


async def test_cancel_and_done_clear_notice(cases: Cases) -> None:
    view = await cases.new(fire_at=NOW + 3 * DAY, advance=(DAY,))
    async with cases.env.factory() as uow:
        reminder = await uow.reminders.get(view.id, for_update=True)
        reminder.cancel(NOW)
        assert (reminder.status, reminder.notice_at) == (ReminderStatus.CANCELLED, None)


@pytest.mark.parametrize(
    "values",
    [
        (timedelta(0),),
        (timedelta(days=367),),
        (timedelta(seconds=90),),
        tuple(timedelta(days=d) for d in range(1, 7)),
    ],
)
def test_invalid_advance(values: tuple[timedelta, ...]) -> None:
    with pytest.raises(InvalidReminderError):
        normalize_advance(values)


def test_advance_is_sorted_and_deduplicated() -> None:
    assert normalize_advance((DAY, 30 * DAY, DAY)) == (30 * DAY, DAY)


@pytest.mark.parametrize(
    ("lead", "text"),
    [
        (7 * DAY, "1 周"),
        (14 * DAY, "2 周"),
        (30 * DAY, "30 天"),
        (35 * DAY, "35 天"),
        (3 * DAY, "3 天"),
        (timedelta(hours=2), "2 小时"),
        (timedelta(minutes=30), "30 分钟"),
        (timedelta(days=1, hours=12), "1 天 12 小时"),
    ],
)
def test_describe_lead(lead: timedelta, text: str) -> None:
    assert describe_lead(lead) == text


def test_describe_advance() -> None:
    assert describe_advance(()) is None
    assert describe_advance((30 * DAY, 7 * DAY, timedelta(hours=1))) == "提前 30 天、1 周、1 小时"


@pytest.mark.parametrize(
    ("text", "value", "canonical"),
    [
        ("P30D", 30 * DAY, "P30D"),
        ("p1w", 7 * DAY, "P7D"),
        ("PT2H", timedelta(hours=2), "PT2H"),
        ("PT90M", timedelta(minutes=90), "PT1H30M"),
        ("P1DT12H", timedelta(days=1, hours=12), "P1DT12H"),
    ],
)
def test_parse_and_format_duration(text: str, value: timedelta, canonical: str) -> None:
    assert parse_duration(text) == value
    assert format_duration(value) == canonical


@pytest.mark.parametrize("text", ["P1M", "P1Y", "P", "PT", "P1DT", "7D", "P0D", "P-1D", "P1.5D"])
def test_invalid_durations(text: str) -> None:
    with pytest.raises(ValueError, match="时长"):
        parse_duration(text)
