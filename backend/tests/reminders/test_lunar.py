"""农历重复规则（RSCALE=CHINESE）：展开、闰月与小月、校验、停机区间，以及经用例创建、到点推进。"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cicada.reminders.adapters.lunar import rscale_of
from cicada.reminders.adapters.rrule import DateutilRecurrenceCalculator
from cicada.reminders.app.create_reminder import CreateReminder, CreateReminderCommand
from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.app.get_reminder import GetReminder
from cicada.reminders.app.preview_reminder import PreviewReminder, PreviewReminderQuery
from cicada.reminders.app.update_reminder import UpdateReminder, UpdateReminderCommand
from cicada.reminders.domain.errors import InvalidRecurrenceError
from tests.reminders.fakes import NOW, Env

SH = ZoneInfo("Asia/Shanghai")
TZ = "Asia/Shanghai"
GRANDMA = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=2"
calc = DateutilRecurrenceCalculator()


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=SH)


async def days(rule: str, anchor: datetime, n: int = 4) -> list[date]:
    """从 anchor 起的前 n 次，取提醒时区的日期。"""
    result: list[date] = []
    cursor = anchor
    for _ in range(n):
        nxt = await calc.first_due(rule, anchor, TZ, cursor)
        if nxt is None:
            break
        result.append(nxt.astimezone(SH).date())
        cursor = nxt + timedelta(seconds=1)
    return result


async def test_yearly_lunar_birthday() -> None:
    got = await days(GRANDMA, local(2026, 12, 7, 8, 0))
    assert got == [date(2026, 12, 10), date(2027, 11, 29), date(2028, 12, 17), date(2029, 12, 6)]


async def test_clock_comes_from_anchor_unless_byhour_given() -> None:
    first = await calc.first_due(GRANDMA, local(2026, 12, 7, 8, 30), TZ, NOW)
    assert first == local(2026, 12, 10, 8, 30)
    rule = GRANDMA + ";BYHOUR=7;BYMINUTE=0"
    assert await calc.first_due(rule, local(2026, 12, 7, 8, 30), TZ, NOW) == local(2026, 12, 10, 7)


async def test_anchor_only_sets_the_lower_bound() -> None:
    # 填「今天 08:00」（已经过了）也能算出今年那次；填在那次之后就从明年算起。
    assert await calc.first_due(GRANDMA, local(2026, 12, 7, 8), TZ, NOW) == local(2026, 12, 10, 8)
    later = await calc.first_due(GRANDMA, local(2026, 12, 11, 8), TZ, NOW)
    assert later == local(2027, 11, 29, 8)


async def test_new_years_eve_is_last_day_of_twelfth_month() -> None:
    rule = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12;BYMONTHDAY=-1"
    got = await days(rule, local(2026, 12, 7, 20))
    assert got == [date(2027, 2, 5), date(2028, 1, 25), date(2029, 2, 12), date(2030, 2, 2)]


async def test_monthly_first_and_fifteenth_counts_leap_month() -> None:
    rule = "FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=1,15"
    got = await days(rule, local(2025, 7, 1, 6), 6)
    # 2025 年六月十五 7-9，闰六月初一 7-25、十五 8-8，七月初一 8-23、十五 9-6，八月初一 9-22
    assert got == [
        date(2025, 7, 9),
        date(2025, 7, 25),
        date(2025, 8, 8),
        date(2025, 8, 23),
        date(2025, 9, 6),
        date(2025, 9, 22),
    ]


@pytest.mark.parametrize(
    ("skip", "expected"),
    [
        ("", [date(2025, 7, 25), date(2026, 7, 14)]),  # 缺省 BACKWARD：没有闰六月的年份用六月
        (";SKIP=BACKWARD", [date(2025, 7, 25), date(2026, 7, 14)]),
        (";SKIP=FORWARD", [date(2025, 7, 25), date(2026, 8, 13)]),  # 顺延到七月
        (";SKIP=OMIT", [date(2025, 7, 25), date(2036, 7, 23)]),  # 下一个闰六月在 2036 年
    ],
)
async def test_leap_month_skip(skip: str, expected: list[date]) -> None:
    rule = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=6L;BYMONTHDAY=1" + skip
    assert await days(rule, local(2025, 1, 1, 9), 2) == expected


async def test_regular_month_does_not_match_leap_month() -> None:
    rule = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=6;BYMONTHDAY=1"
    assert await days(rule, local(2025, 1, 1, 9), 2) == [date(2025, 6, 25), date(2026, 7, 14)]


@pytest.mark.parametrize(
    ("skip", "first"),
    [
        ("", date(2027, 2, 5)),  # 2026 年腊月只有 29 天：提前到二十九
        (";SKIP=FORWARD", date(2027, 2, 6)),  # 顺延到正月初一
        (";SKIP=OMIT", date(2030, 2, 2)),  # 2027、2028 年腊月也是小月，2029 年才有三十
    ],
)
async def test_thirtieth_in_short_month(skip: str, first: date) -> None:
    rule = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12;BYMONTHDAY=30" + skip
    assert (await days(rule, local(2026, 12, 7, 9), 1)) == [first]


async def test_count_until_interval() -> None:
    anchor = local(2026, 12, 7, 8)
    assert await days(GRANDMA + ";COUNT=2", anchor) == [date(2026, 12, 10), date(2027, 11, 29)]
    assert await days(GRANDMA + ";UNTIL=20281231", anchor) == [
        date(2026, 12, 10),
        date(2027, 11, 29),
        date(2028, 12, 17),
    ]
    assert await days(GRANDMA + ";INTERVAL=2", anchor, 2) == [
        date(2026, 12, 10),
        date(2028, 12, 17),
    ]


async def test_series_ends_at_2100() -> None:
    anchor = local(2100, 1, 1, 9)
    got = await days(GRANDMA, anchor)
    assert got == [date(2100, 12, 2)]


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ("FREQ=WEEKLY;RSCALE=CHINESE;BYMONTHDAY=1", "每年.*每月"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTHDAY=1", "BYMONTH"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1", "BYMONTHDAY"),
        ("FREQ=MONTHLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1", "改成每年"),
        ("FREQ=YEARLY;RSCALE=HEBREW;BYMONTH=1;BYMONTHDAY=1", "RSCALE=CHINESE"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=13;BYMONTHDAY=1", "1–12"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=XL;BYMONTHDAY=1", "1–12"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=31", "超出范围"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=-30", "超出范围"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=X", "不对"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1;BYDAY=MO", "BYDAY"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1;BYHOUR=8,20", "一个值"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1;BYSECOND=30", "BYSECOND"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1;SKIP=LATER", "SKIP"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1;COUNT=0", "COUNT"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1;UNTIL=soon", "UNTIL"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12L;BYMONTHDAY=1;SKIP=OMIT", "5 年内"),
    ],
)
async def test_invalid_lunar_rules(rule: str, message: str) -> None:
    with pytest.raises(InvalidRecurrenceError, match=message):
        await calc.validate(rule, NOW, TZ, NOW)


async def test_invalid_timezone_and_out_of_range_year() -> None:
    with pytest.raises(InvalidRecurrenceError):
        await calc.validate(GRANDMA, NOW, "Mars/Base", NOW)
    with pytest.raises(InvalidRecurrenceError, match="2100"):
        await calc.validate(GRANDMA, local(2101, 3, 1, 9), TZ, NOW)


async def test_valid_lunar_rules_and_lowercase() -> None:
    await calc.validate(GRANDMA.lower(), NOW, TZ, NOW)
    await calc.validate("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1,8;BYMONTHDAY=15", NOW, TZ, NOW)
    assert rscale_of("freq=yearly;rscale=chinese") == "CHINESE"
    assert rscale_of("FREQ=DAILY") is None


async def test_series_over_is_not_invalid() -> None:
    anchor = local(2020, 1, 1, 9)
    await calc.validate(GRANDMA + ";COUNT=1", anchor, TZ, NOW)
    assert await calc.first_due(GRANDMA + ";COUNT=1", anchor, TZ, NOW) is None


async def test_window_on_time_and_after_downtime() -> None:
    anchor = local(2026, 12, 7, 8)
    due = local(2026, 12, 10, 8)
    window = await calc.window(GRANDMA, anchor, TZ, due, due + timedelta(seconds=30))
    assert window.latest_due == due
    assert window.skipped == 0
    assert window.next_after_now == local(2027, 11, 29, 8)

    monthly = "FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=1,15"
    window = await calc.window(monthly, anchor, TZ, local(2026, 12, 9, 8), local(2027, 1, 9, 9))
    assert window.latest_due == local(2027, 1, 8, 8)  # 腊月初一
    assert window.skipped == 2  # 十一月初一、十五两次
    assert window.next_after_now == local(2027, 1, 22, 8)

    ended = await calc.window(GRANDMA + ";COUNT=1", anchor, TZ, due, due + timedelta(minutes=1))
    assert ended.latest_due == due
    assert ended.next_after_now is None


# ---------------------------------------------------------------- 用例


async def test_create_update_and_fire_lunar_reminder() -> None:
    env = Env()
    create = CreateReminder(env.factory, env.clock, env.recurrence, env.preferences)
    get = GetReminder(env.factory)
    # 模型按提示填「今天 08:00」（已经过了），日期交给规则
    view = await create(
        CreateReminderCommand(title="外婆生日", fire_at=local(2026, 12, 7, 8), rrule=GRANDMA)
    )
    assert view.next_fire_at == local(2026, 12, 10, 8).astimezone(UTC)
    assert view.recurrence_label == "每年农历十一月初二 08:00"

    single = await create(CreateReminderCommand(title="单次", fire_at=NOW + timedelta(hours=1)))
    update = UpdateReminder(env.factory, env.clock, env.recurrence)
    changed = await update(UpdateReminderCommand(reminder_id=single.id, rrule=GRANDMA))
    assert changed.recurrence_label == "每年农历十一月初二 11:00"  # 钟点沿用原来的提醒时间
    assert changed.next_fire_at == local(2026, 12, 10, 11).astimezone(UTC)

    env.clock.set(local(2026, 12, 10, 8, 0, 20).astimezone(UTC))
    report = await FireDueReminders(env.factory, env.recurrence, env.notifier)(env.clock.now())
    assert report.fired == 1
    after = (await get(view.id)).reminder
    assert after.status == "active"
    assert after.next_fire_at == local(2027, 11, 29, 8).astimezone(UTC)
    assert any(push.title == "提醒：外婆生日" for push in env.notifier.sent)


async def test_preview_uses_rule_not_model_date() -> None:
    """建议卡片的时间：农历日期按规则算，和采纳后创建的提醒一致。"""
    env = Env()
    preview = PreviewReminder(env.clock, env.recurrence, env.preferences)
    create = CreateReminder(env.factory, env.clock, env.recurrence, env.preferences)
    dad = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=3;BYMONTHDAY=29"
    # 模型把三月廿九换算成了 4 月 25 日（实际是 5 月 5 日）
    wrong = local(2027, 4, 25, 8)
    single = NOW + timedelta(hours=1)
    times = await preview(
        [
            PreviewReminderQuery(fire_at=wrong, rrule=dad),
            PreviewReminderQuery(fire_at=single),
            PreviewReminderQuery(fire_at=wrong, rrule="FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=13"),
            PreviewReminderQuery(fire_at=wrong, rrule=dad, timezone="Mars/Base"),
        ]
    )
    assert times == [local(2027, 5, 5, 8).astimezone(UTC), single, None, None]
    created = await create(CreateReminderCommand(title="爸爸生日", fire_at=wrong, rrule=dad))
    assert created.next_fire_at == times[0]
    assert await preview([]) == []
