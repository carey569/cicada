"""用例：推送所有已到点的提醒（worker 唤醒循环每一轮调用一次）。

事务里不调用外部 HTTP，所以分三段：认领到点的提醒、推进状态、写触发记录（``pending``）并提交 →
事务外逐条推送 → 新事务写回投递结果。``reminder_fires.delivery_status = 'pending'`` 兼作发件箱：
进程在两段之间崩溃，2 分钟后的下一轮会补投（超过 24 小时的不再补投）。
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..domain.model import (
    FireKind,
    Reminder,
    ReminderFire,
    ReminderStatus,
)
from ..domain.notice import missed_summary_notice, reminder_notice
from .ports import (
    SUBJECT_TYPE,
    Notification,
    NotificationAction,
    Notifier,
    RecurrenceCalculator,
    UnitOfWork,
    UnitOfWorkFactory,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 50
MAX_BATCHES = 20
"""一次调用最多处理这么多批，防止逻辑错误时原地打转；没处理完的下一轮继续。"""
REDELIVER_AFTER = timedelta(minutes=2)
REMINDER_TTL_SECONDS = 24 * 3600
"""手机离线时推送服务最多保留 24 小时，和「迟到 24 小时内照常推送」一致。"""
REMINDER_ACTIONS = (
    NotificationAction(action="complete", title="完成"),
    NotificationAction(action="snooze-10m", title="10 分钟后"),
)
MISSED_SUMMARY_URL = "/reminders?group=attention"
MISSED_SUMMARY_TAG = "reminder-missed"


@dataclass
class FireReport:
    """一轮的统计。

    Attributes:
        fired: 推送的触发数（含补投）。
        missed: 错过（不推送）的触发数。
        delivered: 累计送达的设备数。
        failed: 累计失败的设备数。
        redelivered: 补投的触发数。
        duplicates: 被唯一索引挡下的重复触发数（说明有逻辑错误）。
    """

    fired: int = 0
    missed: int = 0
    delivered: int = 0
    failed: int = 0
    redelivered: int = 0
    duplicates: int = 0


def reminder_notification(reminder: Reminder, fire: ReminderFire) -> Notification:
    """提醒到点的推送内容（详细设计 §4.10）。

    提前提醒不带按钮：「完成」会把单次提醒整条结束，「10 分钟后」对提前提醒也没有意义。
    """
    notice = reminder_notice(reminder, fire)
    advance = fire.kind is FireKind.ADVANCE
    return Notification(
        title=notice.title,
        body=notice.body,
        url=f"/reminders/{reminder.id}",
        tag=f"reminder-{reminder.id}",
        kind="reminder",
        reminder_id=str(reminder.id),
        fire_id=None if fire.id is None else str(fire.id),
        actions=() if advance else REMINDER_ACTIONS,
        ttl_seconds=REMINDER_TTL_SECONDS,
        urgency="normal" if advance else "high",
    )


class FireDueReminders:
    """``await fire_due(now) -> FireReport``。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        recurrence: RecurrenceCalculator,
        notifier: Notifier,
        *,
        batch_size: int = BATCH_SIZE,
    ) -> None:
        self._uow = uow
        self._recurrence = recurrence
        self._notifier = notifier
        self._batch = batch_size

    async def __call__(self, now: datetime) -> FireReport:
        """处理所有 ``next_fire_at <= now`` 的提醒。"""
        report = FireReport()
        await self._redeliver_stale(now, report)
        for _ in range(MAX_BATCHES):
            plans: list[tuple[Reminder, ReminderFire]] = []
            async with self._uow() as uow:
                due = await uow.reminders.claim_due(now, self._batch)
                for reminder in due:
                    planned = await self._fire_one(uow, reminder, now, report)
                    if planned is not None:
                        plans.append((reminder, planned))
                await uow.commit()
            for reminder, fire in plans:
                await self._deliver(reminder, fire, report)
            if len(due) < self._batch:
                break
        if report.missed:
            await self._notify_missed_summary(report.missed)
        return report

    async def _fire_one(
        self, uow: UnitOfWork, reminder: Reminder, now: datetime, report: FireReport
    ) -> ReminderFire | None:
        if reminder.id is None:  # pragma: no cover  从库里认领的一定有 ID
            raise ValueError("提醒还没有 ID")
        window = None
        if (
            reminder.rrule is not None
            and reminder.due_at is not None
            and not reminder.is_snooze_due(now)
            and not reminder.is_notice_due(now)
        ):
            window = await self._recurrence.window(
                reminder.rrule, reminder.anchor_at, reminder.timezone, reminder.due_at, now
            )
        outcome = reminder.fire(now, window)
        await uow.reminders.save(reminder)
        fire = await uow.reminders.add_fire(ReminderFire.from_outcome(reminder.id, outcome, now))
        if fire is None:
            # 唯一索引兜底：同一次计划时间已经处理过。状态照样推进，不再推送。
            logger.error(
                "提醒 %s 的 %s 已经触发过，跳过重复推送", reminder.id, outcome.occurrence_at
            )
            report.duplicates += 1
            return None
        await uow.events.append(
            "reminders.reminder.fired" if outcome.deliver else "reminders.reminder.missed",
            SUBJECT_TYPE,
            str(reminder.id),
            outcome.as_event_data(fire.id),
        )
        if not outcome.deliver:
            if outcome.kind is not FireKind.ADVANCE:  # 过期的提前提醒悄悄跳过，不算进错过汇总
                report.missed += 1
            return None
        report.fired += 1
        return fire

    async def _deliver(self, reminder: Reminder, fire: ReminderFire, report: FireReport) -> None:
        """事务外推送，再开一个短事务写回投递结果。"""
        result = await self._notifier.notify(reminder_notification(reminder, fire))
        report.delivered += result.delivered
        report.failed += result.failed
        if fire.id is None:  # pragma: no cover
            return
        async with self._uow() as uow:
            current = await uow.reminders.get_fire(fire.id, for_update=True)
            if current is not None:
                current.record_delivery(result.delivered, result.failed)
                await uow.reminders.save_fire(current)
                await uow.commit()

    async def _redeliver_stale(self, now: datetime, report: FireReport) -> None:
        """补投崩溃后留下的 pending 触发：先标记尝试时间并提交（防止别的 worker 同时补投），再投递。"""
        for _ in range(MAX_BATCHES):
            plans: list[tuple[Reminder, ReminderFire]] = []
            async with self._uow() as uow:
                stale = await uow.reminders.claim_stale_pending_fires(
                    now - REDELIVER_AFTER, self._batch
                )
                for fire in stale:
                    reminder = await uow.reminders.get(fire.reminder_id)
                    finished = reminder.status is ReminderStatus.CANCELLED or (
                        not reminder.recurring and reminder.status is ReminderStatus.DONE
                    )
                    if fire.is_stale(now) or finished:
                        fire.give_up()
                    else:
                        fire.start_attempt(now)
                        plans.append((reminder, fire))
                    await uow.reminders.save_fire(fire)
                await uow.commit()
            for reminder, fire in plans:
                logger.warning("补投提醒 %s 的第 %s 次触发", reminder.id, fire.id)
                report.redelivered += 1
                report.fired += 1
                await self._deliver(reminder, fire, report)
            if len(stale) < self._batch:
                break

    async def _notify_missed_summary(self, count: int) -> None:
        notice = missed_summary_notice(count)
        await self._notifier.notify(
            Notification(
                title=notice.title,
                body=notice.body,
                url=MISSED_SUMMARY_URL,
                tag=MISSED_SUMMARY_TAG,
                kind="reminder-missed",
                reminder_id=None,
                fire_id=None,
                actions=(),
                ttl_seconds=REMINDER_TTL_SECONDS,
                urgency="normal",
            )
        )
