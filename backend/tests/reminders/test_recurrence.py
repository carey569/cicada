"""dateutil 的 RecurrenceCalculator：按墙上时间展开、夏令时、校验、停机区间（详细设计 §2.6、§12）。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.reminders.adapters.rrule import DateutilRecurrenceCalculator
from cicada.reminders.domain.errors import InvalidRecurrenceError
from tests.reminders.fakes import NOW

calc = DateutilRecurrenceCalculator()


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


async def occurrences(
    rule: str, anchor: datetime, tz: str, start: datetime, n: int
) -> list[datetime]:
    result: list[datetime] = []
    cursor = start
    for _ in range(n):
        nxt = await calc.first_due(rule, anchor, tz, cursor)
        if nxt is None:
            break
        result.append(nxt)
        cursor = nxt + timedelta(seconds=1)
    return result


async def test_shanghai_daily_nine_is_always_0100z() -> None:
    anchor = utc(2026, 12, 8, 1, 0)  # 北京时间 09:00
    got = await occurrences("FREQ=DAILY", anchor, "Asia/Shanghai", anchor, 5)
    assert got == [utc(2026, 12, 8 + i, 1, 0) for i in range(5)]


async def test_new_york_dst_start() -> None:
    anchor = utc(2026, 3, 6, 14, 0)  # 纽约 3 月 6 日 09:00 EST
    got = await occurrences("FREQ=DAILY", anchor, "America/New_York", anchor, 3)
    assert got == [utc(2026, 3, 6, 14, 0), utc(2026, 3, 7, 14, 0), utc(2026, 3, 8, 13, 0)]


async def test_new_york_dst_end() -> None:
    anchor = utc(2026, 10, 30, 13, 0)  # 纽约 10 月 30 日 09:00 EDT
    got = await occurrences("FREQ=DAILY", anchor, "America/New_York", anchor, 3)
    assert got == [utc(2026, 10, 30, 13, 0), utc(2026, 10, 31, 13, 0), utc(2026, 11, 1, 14, 0)]


async def test_new_york_nonexistent_time_is_pushed_forward() -> None:
    anchor = utc(2026, 3, 7, 7, 30)  # 纽约 3 月 7 日 02:30 EST
    got = await occurrences("FREQ=DAILY", anchor, "America/New_York", anchor, 3)
    # 3 月 8 日 02:30 不存在：按 fold=0（EST）换算成 07:30Z，即当地 03:30 EDT
    assert got == [utc(2026, 3, 7, 7, 30), utc(2026, 3, 8, 7, 30), utc(2026, 3, 9, 6, 30)]


async def test_berlin_ambiguous_time_fires_once_first_occurrence() -> None:
    anchor = utc(2026, 10, 24, 0, 30)  # 柏林 10 月 24 日 02:30 CEST
    got = await occurrences("FREQ=DAILY", anchor, "Europe/Berlin", anchor, 3)
    assert got == [utc(2026, 10, 24, 0, 30), utc(2026, 10, 25, 0, 30), utc(2026, 10, 26, 1, 30)]


async def test_monthly_31st_skips_short_months() -> None:
    anchor = utc(2026, 10, 31, 1, 0)
    got = await occurrences("FREQ=MONTHLY;BYMONTHDAY=31", anchor, "Asia/Shanghai", anchor, 3)
    assert got == [utc(2026, 10, 31, 1, 0), utc(2026, 12, 31, 1, 0), utc(2027, 1, 31, 1, 0)]


async def test_weekly_byday_and_byhour() -> None:
    anchor = utc(2026, 12, 7, 1, 30)  # 周一
    got = await occurrences(
        "FREQ=WEEKLY;BYDAY=MO,WE;BYHOUR=9;BYMINUTE=30", anchor, "Asia/Shanghai", anchor, 3
    )
    assert got == [utc(2026, 12, 7, 1, 30), utc(2026, 12, 9, 1, 30), utc(2026, 12, 14, 1, 30)]


async def test_floating_until_is_local() -> None:
    anchor = utc(2026, 12, 8, 1, 0)
    got = await occurrences("FREQ=DAILY;UNTIL=20261209", anchor, "Asia/Shanghai", anchor, 5)
    assert got == [utc(2026, 12, 8, 1, 0), utc(2026, 12, 9, 1, 0)]
    got = await occurrences("FREQ=DAILY;UNTIL=20261209T010000Z", anchor, "Asia/Shanghai", anchor, 5)
    assert got == [utc(2026, 12, 8, 1, 0), utc(2026, 12, 9, 1, 0)]


async def test_first_due_none_when_series_over() -> None:
    anchor = NOW - timedelta(days=10)
    assert await calc.first_due("FREQ=DAILY;COUNT=3", anchor, "Asia/Shanghai", NOW) is None


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30", "5 年内"),
        ("FREQ=SECONDLY", "1 分钟"),
        ("FREQ=MINUTELY;BYSECOND=0,30", "1 分钟"),
        ("FREQ=MINUTELY;INTERVAL=0", "INTERVAL"),
        ("FREQ=DAILY;COUNT=0", "COUNT"),
        ("BYDAY=MO", "FREQ"),
        ("FREQ=FORTNIGHTLY", "频率"),
        ("FREQ=DAILY;FOO=1", "FOO"),
        ("DTSTART:20261207T090000\nFREQ=DAILY", "只接受一条"),
        ("FREQ=DAILY;FREQ=WEEKLY", "重复"),
        ("FREQ=DAILY;BYDAY=XX", "无法解析"),
        ("FREQ=DAILY;UNTIL=tomorrow", "UNTIL"),
    ],
)
async def test_invalid_rules(rule: str, message: str) -> None:
    with pytest.raises(InvalidRecurrenceError, match=message):
        await calc.validate(rule, NOW, "Asia/Shanghai", NOW)


async def test_invalid_timezone_is_invalid_rule() -> None:
    with pytest.raises(InvalidRecurrenceError):
        await calc.validate("FREQ=DAILY", NOW, "Mars/Base", NOW)


async def test_impossible_daily_rule_times_out_instead_of_blocking() -> None:
    quick = DateutilRecurrenceCalculator(validate_timeout_seconds=0.2)
    with pytest.raises(InvalidRecurrenceError, match="5 年内"):
        await quick.validate("FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30", NOW, "Asia/Shanghai", NOW)


@pytest.mark.parametrize(
    "rule",
    [
        "FREQ=MINUTELY",
        "FREQ=HOURLY;INTERVAL=2",
        "FREQ=WEEKLY;BYDAY=MO,WE,FR",
        "FREQ=MONTHLY;BYMONTHDAY=31",
        "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29",
        "FREQ=DAILY;COUNT=5;UNTIL=20271231",
    ],
)
async def test_valid_rules(rule: str) -> None:
    await calc.validate(rule, NOW, "Asia/Shanghai", NOW)


async def test_window_after_three_days_of_hourly_downtime() -> None:
    anchor = utc(2026, 12, 1, 0, 0)
    due_at = utc(2026, 12, 4, 2, 0)
    now = utc(2026, 12, 7, 2, 30)
    window = await calc.window("FREQ=HOURLY", anchor, "Asia/Shanghai", due_at, now)
    assert window.latest_due == utc(2026, 12, 7, 2, 0)
    assert window.skipped == 72  # 4 日 02:00 到 7 日 01:00
    assert window.next_after_now == utc(2026, 12, 7, 3, 0)


async def test_window_exact_due() -> None:
    anchor = utc(2026, 12, 1, 1, 0)
    window = await calc.window("FREQ=DAILY", anchor, "Asia/Shanghai", NOW - timedelta(hours=1), NOW)
    assert window.latest_due == NOW - timedelta(hours=1)
    assert window.skipped == 0
    assert window.next_after_now == NOW + timedelta(hours=23)


async def test_window_end_of_series() -> None:
    anchor = NOW - timedelta(days=2)
    window = await calc.window("FREQ=DAILY;COUNT=3", anchor, "Asia/Shanghai", NOW, NOW)
    assert window.latest_due == NOW
    assert window.next_after_now is None


async def test_window_caps_huge_counts() -> None:
    anchor = NOW - timedelta(days=10)
    window = await calc.window(
        "FREQ=MINUTELY", anchor, "Asia/Shanghai", anchor, NOW + timedelta(seconds=30)
    )
    assert window.skipped == 10_000
    assert window.latest_due == NOW
    assert window.next_after_now == NOW + timedelta(minutes=1)
