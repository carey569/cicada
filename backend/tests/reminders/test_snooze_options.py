"""推迟选项的换算（按提醒自己的时区，详细设计 §2.7）。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.reminders.domain.errors import InvalidReminderError
from cicada.reminders.domain.snooze import SnoozeHours, resolve_snooze_until

SH = "Asia/Shanghai"


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


NOW = utc(2026, 12, 7, 2, 0)  # 北京时间 10:00


def test_relative_options() -> None:
    assert resolve_snooze_until("10m", now=NOW, timezone=SH) == NOW + timedelta(minutes=10)
    assert resolve_snooze_until("1h", now=NOW, timezone=SH) == NOW + timedelta(hours=1)


def test_tonight_before_and_after_evening() -> None:
    assert resolve_snooze_until("tonight", now=NOW, timezone=SH) == utc(2026, 12, 7, 12, 0)
    late = utc(2026, 12, 7, 12, 30)  # 北京时间 20:30
    assert resolve_snooze_until("tonight", now=late, timezone=SH) == late + timedelta(hours=1)


def test_tomorrow_morning_uses_reminder_timezone() -> None:
    assert resolve_snooze_until("tomorrow-morning", now=NOW, timezone=SH) == utc(2026, 12, 8, 1, 0)
    # 纽约 12 月 6 日 21:00 → 12 月 7 日 09:00 EST
    assert resolve_snooze_until("tomorrow-morning", now=NOW, timezone="America/New_York") == utc(
        2026, 12, 7, 14, 0
    )


def test_configurable_hours() -> None:
    hours = SnoozeHours(morning=7, evening=21)
    assert resolve_snooze_until("tomorrow-morning", now=NOW, timezone=SH, hours=hours) == utc(
        2026, 12, 7, 23, 0
    )
    assert resolve_snooze_until("tonight", now=NOW, timezone=SH, hours=hours) == utc(
        2026, 12, 7, 13, 0
    )
    with pytest.raises(ValueError, match="0–23"):
        SnoozeHours(morning=24)


def test_custom() -> None:
    until = NOW + timedelta(days=2)
    assert resolve_snooze_until("custom", now=NOW, timezone=SH, until=until) == until


@pytest.mark.parametrize(
    "until",
    [
        None,
        NOW + timedelta(seconds=10),
        NOW + timedelta(days=31),
        datetime(2026, 12, 8, 9, 0),
    ],
)
def test_invalid_custom(until: datetime | None) -> None:
    with pytest.raises(InvalidReminderError):
        resolve_snooze_until("custom", now=NOW, timezone=SH, until=until)


def test_unknown_option() -> None:
    with pytest.raises(InvalidReminderError):
        resolve_snooze_until("forever", now=NOW, timezone=SH)  # type: ignore[arg-type]
