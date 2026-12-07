"""用例：采纳一条提醒建议（「记」页卡片上的「设为提醒」）。

中等置信度、或来自链接 / 文档 / 图片的提醒意图只作为建议（共用约定第 10 节第 14 条），
用户点了才创建。创建后在建议上标记 ``accepted`` 和提醒 ID；重复点击不会重复创建。
"""

from ..domain.model import RecordId
from .ports import ReminderLookup, ReminderScheduler, UnitOfWorkFactory
from .views import RecordView, to_record_views


class AcceptReminderSuggestion:
    """把建议交给 reminders 创建（``source='capture'``，带 ``source_record_id``）。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        scheduler: ReminderScheduler,
        reminders: ReminderLookup,
    ) -> None:
        self._uow = uow
        self._scheduler = scheduler
        self._reminders = reminders

    async def __call__(self, record_id: RecordId, suggestion_id: str) -> RecordView:
        """执行。

        Raises:
            RecordNotFoundError: 记录不存在或已删除。
            ReminderSuggestionNotFoundError: 记录上没有这条建议。
            ReminderRejectedError: reminders 拒绝创建（例如时间已经过了）。
        """
        async with self._uow() as uow:
            record = await uow.records.get(record_id)
        suggestion = record.find_suggestion(suggestion_id)
        if not suggestion.accepted:
            scheduled = await self._scheduler.schedule(suggestion.to_intent(), record_id)
            async with self._uow() as uow:
                record = await uow.records.get(record_id, for_update=True)
                current = record.find_suggestion(suggestion_id)
                if not current.accepted:
                    record.accept_suggestion(suggestion_id, scheduled.reminder_id)
                    await uow.records.save(record)
                    await uow.commit()
        [view] = await to_record_views(self._reminders, [record])
        return view
