"""推迟选项 → 推迟到的时间（详细设计 §2.7），按提醒自己的时区换算。"""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from .errors import InvalidReminderError
from .model import require_aware

type SnoozeOption = Literal["10m", "1h", "tonight", "tomorrow-morning", "custom"]

SNOOZE_OPTIONS: tuple[SnoozeOption, ...] = ("10m", "1h", "tonight", "tomorrow-morning", "custom")
CUSTOM_MIN_AHEAD = timedelta(seconds=30)
CUSTOM_MAX_AHEAD = timedelta(days=30)


@dataclass(frozen=True)
class SnoozeHours:
    """「今晚」「明天早上」对应的钟点（``CICADA_REMINDER_EVENING_HOUR`` / ``_MORNING_HOUR``）。"""

    morning: int = 9
    evening: int = 20

    def __post_init__(self) -> None:
        if not (0 <= self.morning <= 23 and 0 <= self.evening <= 23):
            raise ValueError("推迟钟点必须在 0–23 之间")


def _local_at(day: datetime, hour: int, tz: ZoneInfo) -> datetime:
    """当地某天的某个整点，转成 UTC（不存在的时刻按 fold=0 换算）。"""
    return datetime.combine(day.date(), time(hour), tzinfo=tz).astimezone(UTC)


def resolve_snooze_until(
    option: SnoozeOption,
    *,
    now: datetime,
    timezone: str,
    until: datetime | None = None,
    hours: SnoozeHours | None = None,
) -> datetime:
    """算出推迟到的时间（UTC）。

    Raises:
        InvalidReminderError: 选项未知；``custom`` 没给时间、时间没带时区、
            不晚于现在 30 秒或超过 30 天。
    """
    hours = hours or SnoozeHours()
    tz = ZoneInfo(timezone)
    local_now = now.astimezone(tz)
    if option == "10m":
        return now + timedelta(minutes=10)
    if option == "1h":
        return now + timedelta(hours=1)
    if option == "tonight":
        tonight = _local_at(local_now, hours.evening, tz)
        return tonight if tonight > now else now + timedelta(hours=1)
    if option == "tomorrow-morning":
        return _local_at(local_now + timedelta(days=1), hours.morning, tz)
    if option == "custom":
        if until is None:
            raise InvalidReminderError("自定义推迟需要给出 until")
        until = require_aware(until, "until")
        if until < now + CUSTOM_MIN_AHEAD:
            raise InvalidReminderError("推迟时间至少要晚于现在 30 秒")
        if until > now + CUSTOM_MAX_AHEAD:
            raise InvalidReminderError("推迟时间不能超过 30 天")
        return until
    raise InvalidReminderError(f"未知的推迟选项: {option}")
