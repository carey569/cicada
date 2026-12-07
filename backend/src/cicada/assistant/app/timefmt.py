"""给模型和导出文件看的本地时间格式：``2026-11-02 08:10 星期日``。"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
DEFAULT_TIMEZONE = "Asia/Shanghai"


def zone(name: str) -> ZoneInfo:
    """IANA 时区；名字无效时退回 ``Asia/Shanghai``。"""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def local_minute(value: datetime, timezone: str) -> str:
    """换成用户时区、精确到分钟、带星期。"""
    local = value.astimezone(zone(timezone))
    return f"{local:%Y-%m-%d %H:%M} {WEEKDAYS[local.weekday()]}"


def utc_offset(value: datetime, timezone: str) -> str:
    """时区偏移，如 ``UTC+08:00``。"""
    offset = value.astimezone(zone(timezone)).utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"UTC{sign}{minutes // 60:02d}:{minutes % 60:02d}"
