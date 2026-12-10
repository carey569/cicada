"""重复规则文本的通用拆解与校验：公历规则（``rrule.py``）和农历规则（``lunar.py``）共用。"""

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from cicada.reminders.domain.errors import InvalidRecurrenceError

MAX_INTERVAL_OR_COUNT = 100_000


def split_rule(rule: str, allowed: frozenset[str], unsupported: str) -> dict[str, str]:
    """拆成 ``{键: 值}``（键、值都转成大写）；结构不对时抛 ``InvalidRecurrenceError``。

    Args:
        rule: 一条 RRULE（不带 ``RRULE:`` 前缀）。
        allowed: 允许出现的键。
        unsupported: 出现不允许的键时的提示前缀，后面接键名。
    """
    if any(ch in rule for ch in "\r\n") or ":" in rule:
        raise InvalidRecurrenceError("只接受一条 RRULE（不含 DTSTART、EXDATE、RDATE）")
    parts: dict[str, str] = {}
    for chunk in rule.strip().upper().split(";"):
        if not chunk:
            continue
        key, sep, value = chunk.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key or not value:
            raise InvalidRecurrenceError(f"无法解析重复规则的这一段: {chunk}")
        if key not in allowed:
            raise InvalidRecurrenceError(f"{unsupported}: {key}")
        if key in parts:
            raise InvalidRecurrenceError("重复规则里有重复的字段")
        parts[key] = value
    if "FREQ" not in parts:
        raise InvalidRecurrenceError("重复规则必须有 FREQ")
    for key, label in (("INTERVAL", "间隔"), ("COUNT", "次数")):
        raw = parts.get(key)
        if raw is not None and not (raw.isdigit() and 1 <= int(raw) <= MAX_INTERVAL_OR_COUNT):
            raise InvalidRecurrenceError(f"{label}（{key}）必须是 1–{MAX_INTERVAL_OR_COUNT} 的整数")
    return parts


def until_utc(value: str, tz: ZoneInfo) -> datetime:
    """解析 UNTIL：带 ``Z`` 的是 UTC；不带的按提醒时区理解，只有日期时取当天 23:59:59。"""
    try:
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        if "T" in value:
            local = datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=tz)
        else:
            day = datetime.strptime(value, "%Y%m%d")
            local = datetime.combine(day.date(), time(23, 59, 59), tzinfo=tz)
    except ValueError as err:
        raise InvalidRecurrenceError(f"UNTIL 的格式不对: {value}") from err
    return local.astimezone(UTC)
