"""农历重复规则：RFC 7529 ``RSCALE=CHINESE`` 的一个子集，农历换算用 borax（覆盖农历 1900–2100 年）。

支持的写法：

- ``FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=2``：每年农历十一月初二。
  ``BYMONTH`` 可以写多个，闰月加 ``L``（``4L`` 是闰四月）；不带 ``L`` 的只匹配当年的正常月份。
- ``BYMONTHDAY`` 可以写多个：1–30 为初一到三十，-1 到 -29 从月底倒数
  （``BYMONTH=12;BYMONTHDAY=-1`` 是除夕）。
- ``FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=1,15``：每月初一、十五；闰月也算一个月。
- 钟点取 ``BYHOUR`` / ``BYMINUTE``（各一个值），没写的取 ``anchor_at`` 在提醒时区的钟点。
- ``INTERVAL``、``COUNT``、``UNTIL`` 的含义和公历规则相同，从 ``anchor_at`` 所在的农历年（月）起算。
- ``anchor_at`` 只决定钟点和最早从什么时候开始：日期由规则算出，早于 ``anchor_at`` 的不算。
  这样调用方不必自己把农历换算成公历，填今天（或明天）的那个钟点即可。
- ``SKIP``：要的日子当年（当月）没有时怎么办——三十遇到只有 29 天的小月，或者那年没有这个闰月。
  ``BACKWARD`` 提前到当月最后一天 / 同一个月的正常月份，``FORWARD`` 顺延到下个月初一 / 下一个月，
  ``OMIT`` 这一次跳过。**缺省按 BACKWARD**（RFC 7529 的缺省是 OMIT）：提醒宁可提前一天，也别漏掉。

农历日期按提醒时区的本地日期计算。全部是查表计算，开销很小，直接在事件循环里执行。
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from borax.calendars.lunardate import (
    MAX_LUNAR_YEAR,
    MIN_LUNAR_YEAR,
    LCalendars,
    LunarDate,
)

from cicada.reminders.domain.errors import InvalidRecurrenceError, InvalidReminderError
from cicada.reminders.domain.model import SKIPPED_CAP, RecurrenceWindow, validate_timezone

from .rule_parts import split_rule, until_utc

type Skip = Literal["OMIT", "BACKWARD", "FORWARD"]

HORIZON = timedelta(days=5 * 366)
_ALLOWED_KEYS = frozenset(
    {
        "FREQ",
        "RSCALE",
        "SKIP",
        "INTERVAL",
        "COUNT",
        "UNTIL",
        "BYMONTH",
        "BYMONTHDAY",
        "BYHOUR",
        "BYMINUTE",
        "BYSECOND",
        "WKST",
    }
)
_SKIPS: dict[str, Skip] = {"OMIT": "OMIT", "BACKWARD": "BACKWARD", "FORWARD": "FORWARD"}


def rscale_of(rule: str) -> str | None:
    """规则里 ``RSCALE`` 的值（大写）；没有时返回 None，按公历规则处理。"""
    for chunk in rule.split(";"):
        key, _, value = chunk.partition("=")
        if key.strip().upper() == "RSCALE":
            return value.strip().upper()
    return None


@dataclass(frozen=True)
class _Month:
    """农历的一个月。"""

    year: int
    month: int
    leap: bool
    first_day: date
    days: int


@dataclass(frozen=True)
class LunarRule:
    """解析后的农历规则。"""

    freq: Literal["YEARLY", "MONTHLY"]
    interval: int
    count: int | None
    until: datetime | None
    months: tuple[tuple[int, bool], ...]
    """YEARLY 的 ``(月, 是否闰月)``；MONTHLY 为空。"""
    days: tuple[int, ...]
    hour: int | None
    minute: int | None
    skip: Skip


def _int_list(value: str, field: str, low: int, high: int, *, allow_negative: bool) -> list[int]:
    numbers: list[int] = []
    for raw in value.split(","):
        text = raw.strip()
        try:
            number = int(text)
        except ValueError as err:
            raise InvalidRecurrenceError(f"{field} 的值不对: {text}") from err
        ok = low <= number <= high or (allow_negative and -high < number <= -low)
        if not ok:
            raise InvalidRecurrenceError(f"{field} 的值超出范围: {text}")
        numbers.append(number)
    return numbers


def _single(parts: dict[str, str], key: str, high: int) -> int | None:
    raw = parts.get(key)
    if raw is None:
        return None
    if "," in raw:
        raise InvalidRecurrenceError(f"农历重复的 {key} 只能写一个值")
    return _int_list(raw, key, 0, high, allow_negative=False)[0]


def _months(value: str) -> tuple[tuple[int, bool], ...]:
    result: list[tuple[int, bool]] = []
    for raw in value.split(","):
        text = raw.strip()
        leap = text.endswith("L")
        number = text[:-1] if leap else text
        if not number.isdigit() or not 1 <= int(number) <= 12:
            raise InvalidRecurrenceError(f"农历月份（BYMONTH）只能是 1–12，闰月加 L: {text}")
        result.append((int(number), leap))
    return tuple(dict.fromkeys(result))


def parse(rule: str, timezone: str) -> LunarRule:
    """解析农历规则；不合法时抛 ``InvalidRecurrenceError``。"""
    try:
        tz = ZoneInfo(validate_timezone(timezone))
    except InvalidReminderError as err:
        raise InvalidRecurrenceError(str(err)) from err
    parts = split_rule(rule, _ALLOWED_KEYS, "农历重复不支持这个字段")
    if parts.get("RSCALE") != "CHINESE":
        raise InvalidRecurrenceError("只支持农历（RSCALE=CHINESE）")
    freq = parts["FREQ"]
    if freq not in ("YEARLY", "MONTHLY"):
        raise InvalidRecurrenceError("农历重复只支持每年（FREQ=YEARLY）或每月（FREQ=MONTHLY）")
    if "BYMONTHDAY" not in parts:
        raise InvalidRecurrenceError("农历重复要写明是哪一天（BYMONTHDAY）")
    if freq == "YEARLY" and "BYMONTH" not in parts:
        raise InvalidRecurrenceError("每年的农历重复要写明是哪个月（BYMONTH）")
    if freq == "MONTHLY" and "BYMONTH" in parts:
        raise InvalidRecurrenceError("每月的农历重复不能限定月份（BYMONTH），请改成每年")
    _single(parts, "BYSECOND", 0)  # 只能为 0
    skip = _SKIPS.get(parts.get("SKIP", "BACKWARD"))
    if skip is None:
        raise InvalidRecurrenceError("SKIP 只能是 OMIT、BACKWARD 或 FORWARD")
    days = _int_list(parts["BYMONTHDAY"], "BYMONTHDAY", 1, 30, allow_negative=True)
    return LunarRule(
        freq="YEARLY" if freq == "YEARLY" else "MONTHLY",
        interval=int(parts.get("INTERVAL", "1")),
        count=int(parts["COUNT"]) if "COUNT" in parts else None,
        until=until_utc(parts["UNTIL"], tz) if "UNTIL" in parts else None,
        months=_months(parts["BYMONTH"]) if freq == "YEARLY" else (),
        days=tuple(dict.fromkeys(days)),
        hour=_single(parts, "BYHOUR", 23),
        minute=_single(parts, "BYMINUTE", 59),
        skip=skip,
    )


# ---------------------------------------------------------------------- 历法


@lru_cache(maxsize=256)
def _year_months(year: int) -> tuple[_Month, ...]:
    """农历某年的所有月份（含闰月），按先后排列。"""
    leap_month = LCalendars.leap_month(year)
    order = [(m, False) for m in range(1, 13)]
    if leap_month:
        order.insert(leap_month, (leap_month, True))
    months: list[_Month] = []
    for month, leap in order:
        first = LunarDate(year, month, 1, int(leap)).to_solar_date()
        days = LCalendars.ndays(year, month, int(leap))
        months.append(_Month(year, month, leap, first, days))
    return tuple(months)


def _month_after(month: _Month) -> _Month | None:
    months = _year_months(month.year)
    index = months.index(month)
    if index + 1 < len(months):
        return months[index + 1]
    if month.year + 1 > MAX_LUNAR_YEAR:
        return None
    return _year_months(month.year + 1)[0]


def _find_month(year: int, month: int, leap: bool) -> _Month | None:
    for item in _year_months(year):
        if item.month == month and item.leap == leap:
            return item
    return None


def _day_in(month: _Month, day: int, skip: Skip) -> date | None:
    """某个月的第 ``day`` 天（负数从月底倒数）；这个月没有那一天时按 ``skip`` 处理。"""
    number = day if day > 0 else month.days + 1 + day
    if number <= month.days:
        return month.first_day + timedelta(days=number - 1)
    if skip == "BACKWARD":
        return month.first_day + timedelta(days=month.days - 1)
    if skip == "FORWARD":
        return month.first_day + timedelta(days=month.days)
    return None


def _resolve_month(year: int, month: int, leap: bool, skip: Skip) -> _Month | None:
    """某年的某个月；那年没有这个闰月时按 ``skip`` 处理。"""
    found = _find_month(year, month, leap)
    if found is not None or not leap:
        return found
    regular = _find_month(year, month, False)
    if regular is None or skip == "OMIT":  # pragma: no cover  正常月份每年都有
        return None
    return regular if skip == "BACKWARD" else _month_after(regular)


def _dates_in_year(rule: LunarRule, year: int) -> list[date]:
    found: set[date] = set()
    for month, leap in rule.months:
        target = _resolve_month(year, month, leap, rule.skip)
        if target is None:
            continue
        for day in rule.days:
            value = _day_in(target, day, rule.skip)
            if value is not None:
                found.add(value)
    return sorted(found)


def _dates_in_month(rule: LunarRule, month: _Month) -> list[date]:
    found = {_day_in(month, day, rule.skip) for day in rule.days}
    return sorted(d for d in found if d is not None)


def _lunar_of(day: date) -> tuple[int, int, bool]:
    lunar = LunarDate.from_solar_date(day.year, day.month, day.day)
    return lunar.year, lunar.month, bool(lunar.leap)


def _candidate_dates(rule: LunarRule, start: date) -> Iterator[date]:
    """从 ``start`` 所在的农历年（月）起，按 INTERVAL 依次给出规则命中的公历日期（可能早于 start）。"""
    year, month, leap = _lunar_of(start)
    if rule.freq == "YEARLY":
        for current in range(year, MAX_LUNAR_YEAR + 1, rule.interval):
            yield from _dates_in_year(rule, current)
        return
    cursor = _find_month(year, month, leap)
    while cursor is not None:
        yield from _dates_in_month(rule, cursor)
        for _ in range(rule.interval):
            cursor = _month_after(cursor)
            if cursor is None:
                return


def occurrences(rule: LunarRule, anchor_at: datetime, timezone: str) -> Iterator[datetime]:
    """按时间先后给出每一次的计划时间（UTC），不早于 ``anchor_at``；到 COUNT、UNTIL 或 2100 年为止。"""
    tz = ZoneInfo(timezone)
    anchor = anchor_at.astimezone(UTC)
    local = anchor.astimezone(tz)
    if not MIN_LUNAR_YEAR < local.year <= MAX_LUNAR_YEAR:
        raise InvalidRecurrenceError(f"农历只支持 {MIN_LUNAR_YEAR + 1}–{MAX_LUNAR_YEAR} 年")
    clock = time(
        local.hour if rule.hour is None else rule.hour,
        local.minute if rule.minute is None else rule.minute,
    )
    produced = 0
    last: datetime | None = None
    for day in _candidate_dates(rule, local.date()):
        value = datetime.combine(day, clock, tzinfo=tz).astimezone(UTC)
        if value < anchor or (last is not None and value <= last):
            continue
        if rule.until is not None and value > rule.until:
            return
        yield value
        last = value
        produced += 1
        if rule.count is not None and produced >= rule.count:
            return


# ---------------------------------------------------------------------- RecurrenceCalculator


def _first_from(
    rule: LunarRule, anchor_at: datetime, timezone: str, start: datetime
) -> datetime | None:
    for value in occurrences(rule, anchor_at, timezone):
        if value >= start:
            return value
    return None


def validate(rule: str, anchor_at: datetime, timezone: str, now: datetime) -> None:
    """规则能解析，且从 ``max(anchor_at, now)`` 起 5 年内至少有一次。

    从现在起没有、但以前有过的（COUNT / UNTIL 已经用完）不算规则不合法，交给 ``first_due`` 返回 None。
    """
    parsed = parse(rule, timezone)
    anchor = anchor_at.astimezone(UTC)
    start = max(anchor, now.astimezone(UTC))
    first = _first_from(parsed, anchor, timezone, start)
    if first is not None and first <= start + HORIZON:
        return
    if (
        first is None
        and anchor < start
        and _first_from(parsed, anchor, timezone, anchor) is not None
    ):
        return
    raise InvalidRecurrenceError("这个农历重复规则在 5 年内不会发生")


def first_due(
    rule: str, anchor_at: datetime, timezone: str, not_before: datetime
) -> datetime | None:
    """第一个不早于 ``not_before`` 的计划时间（UTC）。"""
    return _first_from(parse(rule, timezone), anchor_at, timezone, not_before.astimezone(UTC))


def window(
    rule: str, anchor_at: datetime, timezone: str, due_at: datetime, now: datetime
) -> RecurrenceWindow:
    """``[due_at, now]`` 里最晚的一次、更早被跳过的次数、严格晚于 now 的下一次。"""
    parsed = parse(rule, timezone)
    due, now = due_at.astimezone(UTC), now.astimezone(UTC)
    latest: datetime | None = None
    count = 0
    for value in occurrences(parsed, anchor_at, timezone):
        if value < due:
            continue
        if value > now:
            return RecurrenceWindow(latest, min(max(count - 1, 0), SKIPPED_CAP), value)
        latest = value
        count += 1
    return RecurrenceWindow(latest, min(max(count - 1, 0), SKIPPED_CAP), None)
