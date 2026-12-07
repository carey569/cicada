"""接入 worker 唤醒循环的截止时间来源（平台的 ``DeadlineSource``）。"""

import logging
from datetime import datetime

from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.app.next_due_time import NextDueTime

logger = logging.getLogger(__name__)


class RemindersSource:
    """``run_due`` 推送所有已到点的提醒；``next_deadline`` 是最近的 ``next_fire_at``。"""

    name = "reminders"

    def __init__(self, fire_due: FireDueReminders, next_due: NextDueTime) -> None:
        self._fire_due = fire_due
        self._next_due = next_due

    async def run_due(self, now: datetime) -> None:
        """处理所有已到点的提醒（含崩溃后的补投）。"""
        report = await self._fire_due(now)
        if report.fired or report.missed or report.duplicates:
            logger.info(
                "提醒到点：推送 %s，错过 %s，补投 %s，送达设备 %s，失败 %s",
                report.fired,
                report.missed,
                report.redelivered,
                report.delivered,
                report.failed,
            )

    async def next_deadline(self) -> datetime | None:
        """最近一个要处理的提醒时间；没有返回 None。"""
        return await self._next_due()
