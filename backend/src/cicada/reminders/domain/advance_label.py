"""提前提醒的中文描述：「提前 30 天、1 周」「还有 2 小时」。"""

from collections.abc import Iterable
from datetime import timedelta

_DAY_MINUTES = 24 * 60


def describe_lead(lead: timedelta) -> str:
    """30 天 →「30 天」、7 天 →「1 周」、2 小时 →「2 小时」、1 天 12 小时 →「1 天 12 小时」。"""
    minutes = int(lead.total_seconds() // 60)
    days, rest = divmod(minutes, _DAY_MINUTES)
    hours, minutes = divmod(rest, 60)
    parts: list[str] = []
    if days and not rest and days % 7 == 0 and days <= 28:
        return f"{days // 7} 周"
    if days:
        parts.append(f"{days} 天")
    if hours:
        parts.append(f"{hours} 小时")
    if minutes:
        parts.append(f"{minutes} 分钟")
    return " ".join(parts) or "0 分钟"


def describe_advance(advance: Iterable[timedelta]) -> str | None:
    """「提前 30 天、1 周」；没有提前提醒返回 None。"""
    leads = [describe_lead(lead) for lead in advance]
    return "提前 " + "、".join(leads) if leads else None
