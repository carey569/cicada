"""重复规则的中文描述（提醒列表、推送正文用），只覆盖常见形式，其它显示「自定义重复」。

纯字符串处理，不展开规则：``FREQ=DAILY`` →「每天 09:00」、``FREQ=WEEKLY;BYDAY=MO,WE`` →「每周一、三 09:00」、
``FREQ=MONTHLY;BYMONTHDAY=1`` →「每月 1 日 09:00」、``FREQ=YEARLY`` →「每年 3 月 8 日 09:00」、
带 ``INTERVAL`` 的 →「每 2 周……」。
"""

from datetime import datetime
from zoneinfo import ZoneInfo

CUSTOM_LABEL = "自定义重复"
_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_WEEKDAY_NAMES = dict(zip(_WEEKDAYS, "一二三四五六日", strict=True))
_IGNORED = frozenset({"COUNT", "UNTIL", "WKST", "BYSECOND"})


def _parse(rule: str) -> dict[str, str] | None:
    parts: dict[str, str] = {}
    for chunk in rule.split(";"):
        if not chunk:
            continue
        key, sep, value = chunk.partition("=")
        if not sep or not value:
            return None
        parts[key.strip().upper()] = value.strip().upper()
    return parts


def _single_int(value: str | None, low: int, high: int) -> int | None:
    if value is None:
        return None
    if "," in value:
        return None
    try:
        number = int(value)
    except ValueError:
        return None
    return number if low <= number <= high else None


def describe_recurrence(rule: str | None, anchor_at: datetime, timezone: str) -> str | None:
    """返回中文描述；单次提醒返回 None。"""
    if rule is None:
        return None
    parts = _parse(rule)
    if parts is None or "FREQ" not in parts:
        return CUSTOM_LABEL
    local = anchor_at.astimezone(ZoneInfo(timezone))
    freq = parts.pop("FREQ")
    interval = _single_int(parts.pop("INTERVAL", "1"), 1, 10_000)
    if interval is None:
        return CUSTOM_LABEL
    for key in _IGNORED:
        parts.pop(key, None)

    raw_hour, raw_minute = parts.pop("BYHOUR", None), parts.pop("BYMINUTE", None)
    hour = _single_int(raw_hour, 0, 23)
    minute = _single_int(raw_minute, 0, 59)
    if (raw_hour is not None and hour is None) or (raw_minute is not None and minute is None):
        return CUSTOM_LABEL  # 一天多个钟点
    clock = f"{local.hour if hour is None else hour:02d}:{local.minute if minute is None else minute:02d}"
    every = "每" if interval == 1 else f"每 {interval} "

    if freq == "MINUTELY" and not parts and hour is None and minute is None:
        return f"每 {interval} 分钟"
    if freq == "HOURLY" and not parts and hour is None:
        return "每小时" if interval == 1 else f"每 {interval} 小时"
    if freq == "DAILY" and not parts:
        return f"{every}天 {clock}"
    if freq == "WEEKLY" and set(parts) <= {"BYDAY"}:
        days = parts.get("BYDAY", _WEEKDAYS[local.weekday()]).split(",")
        if any(d not in _WEEKDAY_NAMES for d in days):
            return CUSTOM_LABEL
        ordered = [d for d in _WEEKDAYS if d in days]
        if interval == 1 and len(ordered) == 7:
            return f"每天 {clock}"
        if interval == 1 and ordered == list(_WEEKDAYS[:5]):
            return f"每个工作日 {clock}"
        names = "、".join(_WEEKDAY_NAMES[d] for d in ordered)
        prefix = "每周" if interval == 1 else f"每 {interval} 周的周"
        return f"{prefix}{names} {clock}"
    if freq == "MONTHLY" and set(parts) <= {"BYMONTHDAY"}:
        day = _single_int(parts.get("BYMONTHDAY", str(local.day)), 1, 31)
        if day is None:
            return CUSTOM_LABEL
        prefix = "每月" if interval == 1 else f"每 {interval} 个月的"
        return f"{prefix} {day} 日 {clock}"
    if freq == "YEARLY" and set(parts) <= {"BYMONTH", "BYMONTHDAY"}:
        month = _single_int(parts.get("BYMONTH", str(local.month)), 1, 12)
        day = _single_int(parts.get("BYMONTHDAY", str(local.day)), 1, 31)
        if month is None or day is None:
            return CUSTOM_LABEL
        prefix = "每年" if interval == 1 else f"每 {interval} 年的"
        return f"{prefix} {month} 月 {day} 日 {clock}"
    return CUSTOM_LABEL
