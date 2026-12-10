"""新建、预览共用：按规则定下锚点和第一次计划时间。"""

from datetime import datetime

from ..domain.model import lunar_anchor
from .ports import RecurrenceCalculator


async def first_schedule(
    recurrence: RecurrenceCalculator,
    fire_at: datetime,
    rrule: str | None,
    timezone: str,
    now: datetime,
) -> tuple[datetime, datetime | None]:
    """返回（锚点，第一个不早于 now 的计划时间）；单次提醒的计划时间为 None（取锚点）。

    农历规则的日期由规则算出，``fire_at`` 只定钟点和下限（见 ``lunar_anchor``）。

    Raises:
        InvalidRecurrenceError: RRULE 不合法。
    """
    anchor = lunar_anchor(fire_at, rrule, timezone, now)
    if rrule is None:
        return anchor, None
    await recurrence.validate(rrule, anchor, timezone, now)
    return anchor, await recurrence.first_due(rrule, anchor, timezone, now)
