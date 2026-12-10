"""用例：预览新建提醒后第一次提醒的时间，不保存（records 的提醒建议卡片显示用）。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from ..domain.errors import ReminderError
from ..domain.model import normalize_rrule, require_aware, validate_timezone
from ._schedule import first_schedule
from .ports import Clock, RecurrenceCalculator, UserPreferences


@dataclass(frozen=True)
class PreviewReminderQuery:
    """和 ``CreateReminderCommand`` 的时间字段含义相同；``timezone`` 为空时用用户时区。"""

    fire_at: datetime
    rrule: str | None = None
    timezone: str | None = None


class PreviewReminder:
    """按新建提醒的规则算出第一次提醒的时间。

    模型给的时间不一定是第一次提醒的时间：农历日期常常换算错，重复规则的第一次也可能不在
    ``fire_at`` 当天。建议卡片显示这里算出的时间，和采纳后实际创建的提醒一致。
    """

    def __init__(
        self, clock: Clock, recurrence: RecurrenceCalculator, preferences: UserPreferences
    ) -> None:
        self._clock = clock
        self._recurrence = recurrence
        self._preferences = preferences

    async def __call__(self, queries: Sequence[PreviewReminderQuery]) -> list[datetime | None]:
        """逐条返回第一次提醒的时间；参数不合法、规则无效或已经没有未来的时间时为 None。"""
        if not queries:
            return []
        now = self._clock.now()
        default_timezone = await self._preferences.timezone_name()
        results: list[datetime | None] = []
        for query in queries:
            try:
                results.append(await self._preview(query, default_timezone, now))
            except ReminderError:
                results.append(None)
        return results

    async def _preview(
        self, query: PreviewReminderQuery, default_timezone: str, now: datetime
    ) -> datetime | None:
        fire_at = require_aware(query.fire_at, "fireAt")
        timezone = validate_timezone(query.timezone or default_timezone)
        rrule = normalize_rrule(query.rrule)
        anchor, first_due = await first_schedule(self._recurrence, fire_at, rrule, timezone, now)
        return anchor if rrule is None else first_due
