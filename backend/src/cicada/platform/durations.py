"""ISO 8601 时长（提醒的「提前多久」）的解析与格式化，给各领域的适配器用。

只接受周、天、小时、分钟：``P30D``、``P1W``、``PT2H``、``PT30M``、``P1DT12H``。
年和月（``P1Y``、``P1M``）长度不固定，不接受；「提前一个月」写成 ``P30D``。
"""

import re
from datetime import timedelta

_PATTERN = re.compile(
    r"^P(?:(?P<weeks>\d+)W)?(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?)?$"
)
MAX_TEXT_LENGTH = 32


def parse_duration(text: str) -> timedelta:
    """``P7D`` → 7 天。

    Raises:
        ValueError: 格式不对、含年或月、或者为零。
    """
    value = text.strip().upper()
    match = _PATTERN.fullmatch(value) if len(value) <= MAX_TEXT_LENGTH else None
    if match is None or value in ("P", "PT") or value.endswith("T"):
        raise ValueError(f"时长要写成 ISO 8601 的周、天、小时或分钟，如 P7D、PT2H: {text}")
    parts = {k: int(v) for k, v in match.groupdict().items() if v is not None}
    result = timedelta(
        weeks=parts.get("weeks", 0),
        days=parts.get("days", 0),
        hours=parts.get("hours", 0),
        minutes=parts.get("minutes", 0),
    )
    if result <= timedelta(0):
        raise ValueError(f"时长必须大于 0: {text}")
    return result


def format_duration(value: timedelta) -> str:
    """7 天 → ``P7D``；1 天 12 小时 → ``P1DT12H``（不足一分钟的部分舍去）。"""
    minutes = int(value.total_seconds() // 60)
    days, rest = divmod(minutes, 24 * 60)
    hours, minutes = divmod(rest, 60)
    text = "P" + (f"{days}D" if days else "")
    if hours or minutes:
        text += "T" + (f"{hours}H" if hours else "") + (f"{minutes}M" if minutes else "")
    return text if text != "P" else "PT0M"
