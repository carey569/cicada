"""用例：删除记录（软删除，共用约定第 11 节第 4 条）。

1. 取消由这条记录识别出、还没触发的提醒（调用 reminders，独立事务）；已经响过、已完成的保留。
2. 软删除记录，同一事务物理删除分块（检索不再命中），写事件 ``records.record.deleted``。
3. 原文件保留 30 天可恢复，之后由每日维护清理（``PurgeDeletedRecords``）。
"""

import logging

from ..domain.model import RecordId
from .ports import SUBJECT_TYPE, Clock, ReminderLookup, ReminderScheduler, UnitOfWorkFactory
from .views import DeleteResult

logger = logging.getLogger(__name__)

_KEPT_STATUSES = frozenset({"active", "fired", "missed", "done"})


class DeleteRecord:
    """软删除并取消还没触发的提醒。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        scheduler: ReminderScheduler,
        reminders: ReminderLookup,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._scheduler = scheduler
        self._reminders = reminders
        self._clock = clock

    async def __call__(self, record_id: RecordId) -> DeleteResult:
        """执行。

        Raises:
            RecordNotFoundError: 不存在或已删除。
        """
        async with self._uow() as uow:
            record = await uow.records.get(record_id)
        cancelled = await self._scheduler.cancel_for_record(record_id)
        kept = 0
        if record.known_reminder_ids() or cancelled:
            linked = await self._reminders.for_records([record_id])
            kept = sum(1 for r in linked.get(record_id, []) if r.status in _KEPT_STATUSES)
        async with self._uow() as uow:
            record = await uow.records.get(record_id, for_update=True)
            record.delete(self._clock.now())
            await uow.records.save(record)
            await uow.records.delete_chunks(record_id)
            await uow.events.append(
                "records.record.deleted",
                SUBJECT_TYPE,
                str(record_id),
                {"kind": record.kind.value, "remindersCancelled": cancelled, "remindersKept": kept},
            )
            await uow.commit()
        logger.info("删除记录 %s（取消提醒 %s 个，保留 %s 个）", record_id, cancelled, kept)
        return DeleteResult(reminders_cancelled=cancelled, reminders_kept=kept)
