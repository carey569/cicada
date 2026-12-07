"""用例：重试加工（``POST /records/{id}/retry``，详细设计 §5.8）。

``failed`` 保留已完成的检查点；``ready`` 但带 ``link_fetch_failed`` / ``enrich_failed`` /
``embedding_failed`` 时从对应阶段重做；其它状态 → ``RECORD_NOT_RETRYABLE``。
"""

from ..domain.model import RecordId
from .config import RecordsConfig
from .ports import (
    PROCESS_JOB,
    ReminderLookup,
    UnitOfWorkFactory,
    process_dedupe_key,
)
from .views import RecordView, to_record_views


class RetryProcessing:
    """回到 ``pending`` 并在同一事务里入队新任务（重新计数尝试次数）。"""

    def __init__(
        self, uow: UnitOfWorkFactory, reminders: ReminderLookup, config: RecordsConfig
    ) -> None:
        self._uow = uow
        self._reminders = reminders
        self._config = config

    async def __call__(self, record_id: RecordId) -> RecordView:
        """执行。

        Raises:
            RecordNotFoundError: 不存在或已删除。
            RecordNotRetryableError: 当前状态不能重试。
        """
        async with self._uow() as uow:
            record = await uow.records.get(record_id, for_update=True)
            record.request_retry()
            await uow.records.save(record)
            await uow.jobs.enqueue(
                PROCESS_JOB,
                {"record_id": str(record_id)},
                dedupe_key=process_dedupe_key(record_id),
                max_attempts=self._config.process_max_attempts,
            )
            await uow.commit()
        [view] = await to_record_views(self._reminders, [record])
        return view
