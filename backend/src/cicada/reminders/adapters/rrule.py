"""``RecurrenceCalculator`` 的 dateutil 实现（详细设计 §2.6）。

- **按墙上时间展开**：``anchor_at`` 转成提醒时区的本地时间作为 DTSTART，展开出的每个时间保持本地
  时区（``ZoneInfo``），再转回 UTC。「每天 9 点」在夏令时切换前后都是当地 9 点。
- **不存在的时刻**（夏令时开始时跳过的那一小时）按 ``fold=0`` 换算，落到跳过后的时间（顺延约 1 小时）；
  **重复的时刻**（夏令时结束时回拨的那一小时）取第一次。
- ``UNTIL`` 没带 ``Z`` 时按提醒时区理解（只有日期时取当天 23:59:59），换成 UTC 再交给 dateutil。
- 和 dateutil 比较的时间一律用 UTC：同一个 ``ZoneInfo`` 的两个时间比较时会忽略 ``fold``。
- 校验里「5 年内至少有一次」对永远不会发生的规则（如 2 月 30 日）可能要扫到 9999 年，耗时秒级，
  所以放到线程里并限时；其余计算都是对合法规则的展开，开销很小，直接在事件循环里执行。
"""

import asyncio
import warnings
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from dateutil.rrule import rrule, rrulestr

from cicada.reminders.domain.errors import InvalidRecurrenceError, InvalidReminderError
from cicada.reminders.domain.model import (
    MISSED_AFTER,
    SKIPPED_CAP,
    RecurrenceWindow,
    validate_timezone,
)

MIN_INTERVAL = timedelta(minutes=1)
HORIZON = timedelta(days=5 * 366)
CHECK_COUNT = 10
VALIDATE_TIMEOUT_SECONDS = 1.0
MAX_INTERVAL_OR_COUNT = 100_000

_ALLOWED_KEYS = frozenset(
    {
        "FREQ",
        "INTERVAL",
        "COUNT",
        "UNTIL",
        "BYSECOND",
        "BYMINUTE",
        "BYHOUR",
        "BYDAY",
        "BYMONTHDAY",
        "BYYEARDAY",
        "BYWEEKNO",
        "BYMONTH",
        "BYSETPOS",
        "WKST",
    }
)
_FREQS = frozenset({"MINUTELY", "HOURLY", "DAILY", "WEEKLY", "MONTHLY", "YEARLY"})


def _parts(rule: str) -> list[tuple[str, str]]:
    """拆成 ``(键, 值)``；结构不对时抛 ``InvalidRecurrenceError``。"""
    if any(ch in rule for ch in "\r\n") or ":" in rule:
        raise InvalidRecurrenceError("只接受一条 RRULE（不含 DTSTART、EXDATE、RDATE）")
    parts: list[tuple[str, str]] = []
    for chunk in rule.strip().upper().split(";"):
        if not chunk:
            continue
        key, sep, value = chunk.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key or not value:
            raise InvalidRecurrenceError(f"无法解析重复规则的这一段: {chunk}")
        if key not in _ALLOWED_KEYS:
            raise InvalidRecurrenceError(f"不支持的重复规则字段: {key}")
        parts.append((key, value))
    keys = [k for k, _ in parts]
    if len(keys) != len(set(keys)):
        raise InvalidRecurrenceError("重复规则里有重复的字段")
    freq = dict(parts).get("FREQ")
    if freq is None:
        raise InvalidRecurrenceError("重复规则必须有 FREQ")
    if freq == "SECONDLY":
        raise InvalidRecurrenceError("不支持按秒重复，间隔不能小于 1 分钟")
    if freq not in _FREQS:
        raise InvalidRecurrenceError(f"不支持的重复频率: {freq}")
    for key, label in (("INTERVAL", "间隔"), ("COUNT", "次数")):
        raw = dict(parts).get(key)
        if raw is not None and not (raw.isdigit() and 1 <= int(raw) <= MAX_INTERVAL_OR_COUNT):
            raise InvalidRecurrenceError(f"{label}（{key}）必须是 1–{MAX_INTERVAL_OR_COUNT} 的整数")
    return parts


def _normalize_until(value: str, tz: ZoneInfo) -> str:
    """把 UNTIL 换成 UTC 的 ``YYYYMMDDTHHMMSSZ``。"""
    if value.endswith("Z"):
        return value
    try:
        if "T" in value:
            local = datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=tz)
        else:
            day = datetime.strptime(value, "%Y%m%d")
            local = datetime.combine(day.date(), time(23, 59, 59), tzinfo=tz)
    except ValueError as err:
        raise InvalidRecurrenceError(f"UNTIL 的格式不对: {value}") from err
    return local.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _build(rule: str, anchor_at: datetime, timezone: str) -> rrule:
    """解析成 dateutil 的 rrule，DTSTART 为提醒时区的本地时间。"""
    try:
        tz = ZoneInfo(validate_timezone(timezone))
    except InvalidReminderError as err:
        raise InvalidRecurrenceError(str(err)) from err
    parts = _parts(rule)
    if any(
        k == "BYSECOND" and any(v.strip() != "0" for v in value.split(",")) for k, value in parts
    ):
        raise InvalidRecurrenceError("间隔不能小于 1 分钟（BYSECOND 只能为 0）")
    text = ";".join(f"{k}={_normalize_until(v, tz) if k == 'UNTIL' else v}" for k, v in parts)
    dtstart = anchor_at.astimezone(tz).replace(microsecond=0)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # COUNT 和 UNTIL 同时出现时 dateutil 只给警告
            parsed = rrulestr(text, dtstart=dtstart)
    except (ValueError, TypeError, IndexError, KeyError) as err:
        raise InvalidRecurrenceError(f"无法解析重复规则: {err}") from err
    if not isinstance(parsed, rrule):  # pragma: no cover  单条 RRULE 一定解析成 rrule
        raise InvalidRecurrenceError("只接受一条 RRULE")
    return parsed


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _first_within(parsed: rrule, start: datetime, end: datetime) -> datetime | None:
    """``[start, end]`` 里的第一次（UTC）。"""
    for occurrence in parsed.xafter(start, inc=True):
        value = _utc(occurrence)
        return value if value <= end else None
    return None


def _check_occurs(parsed: rrule, anchor: datetime, start: datetime) -> None:
    """5 年内至少有一次；接下来最多 10 次，相邻两次间隔不小于 1 分钟。

    从 ``start`` 起没有、但 ``[anchor, start]`` 里有过的（COUNT / UNTIL 已经用完）不算规则不合法，
    交给 ``first_due`` 返回 None，由领域对象报「没有未来的次数」（``REMINDER_IN_PAST``）。
    """
    if _first_within(parsed, start, start + HORIZON) is None:
        if anchor < start and _first_within(parsed, anchor, start) is not None:
            return
        raise InvalidRecurrenceError("这个重复规则在 5 年内不会发生")
    previous: datetime | None = None
    for index, occurrence in enumerate(parsed.xafter(start, inc=True)):
        if index >= CHECK_COUNT:
            break
        value = _utc(occurrence)
        if previous is not None and value - previous < MIN_INTERVAL:
            raise InvalidRecurrenceError("重复间隔不能小于 1 分钟")
        previous = value


class DateutilRecurrenceCalculator:
    """用 dateutil 展开 RRULE。"""

    def __init__(self, validate_timeout_seconds: float = VALIDATE_TIMEOUT_SECONDS) -> None:
        self._timeout = validate_timeout_seconds

    async def validate(self, rule: str, anchor_at: datetime, timezone: str, now: datetime) -> None:
        """不合法时抛 ``InvalidRecurrenceError``。"""
        parsed = _build(rule, anchor_at, timezone)
        start = max(_utc(anchor_at), _utc(now))
        try:
            async with asyncio.timeout(self._timeout):
                await asyncio.to_thread(_check_occurs, parsed, _utc(anchor_at), start)
        except TimeoutError as err:
            raise InvalidRecurrenceError("这个重复规则在 5 年内不会发生，或者过于复杂") from err

    async def first_due(
        self, rule: str, anchor_at: datetime, timezone: str, not_before: datetime
    ) -> datetime | None:
        """第一个不早于 ``not_before`` 的计划时间（UTC）。"""
        parsed = _build(rule, anchor_at, timezone)
        for occurrence in parsed.xafter(_utc(not_before), inc=True):
            return _utc(occurrence)
        return None

    async def window(
        self, rule: str, anchor_at: datetime, timezone: str, due_at: datetime, now: datetime
    ) -> RecurrenceWindow:
        """``[due_at, now]`` 里最晚的一次、更早被跳过的次数、严格晚于 now 的下一次。

        区间里的次数超过 10 000 时，从 ``now - 24h`` 处重新取最后一次，``skipped`` 记为 10 000（近似）。
        """
        parsed = _build(rule, anchor_at, timezone)
        now = _utc(now)
        latest: datetime | None = None
        count = 0
        capped = False
        for occurrence in parsed.xafter(_utc(due_at), inc=True):
            value = _utc(occurrence)
            if value > now:
                break
            latest = value
            count += 1
            if count > SKIPPED_CAP:
                capped = True
                break
        if capped:
            recent = [_utc(o) for o in parsed.between(now - MISSED_AFTER, now, inc=True)]
            if recent:
                latest = recent[-1]
            skipped = SKIPPED_CAP
        else:
            skipped = max(count - 1, 0)
        next_after = None
        for occurrence in parsed.xafter(now, inc=False):
            next_after = _utc(occurrence)
            break
        return RecurrenceWindow(latest_due=latest, skipped=skipped, next_after_now=next_after)
