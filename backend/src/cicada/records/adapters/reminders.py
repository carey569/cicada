"""跨领域：``ReminderScheduler``、``ReminderLookup`` 的实现，调用 reminders 导出的用例。

reminders 必须在 records 之前构建（``MODULE_BUILDERS`` 里排在前面）。这里在调用时才从注册表取用例：
只装了 records 的测试里没有 reminders，创建提醒会被当作「reminders 拒绝」降级为建议，查询返回空。
"""

import logging
from collections.abc import Sequence
from datetime import datetime

from cicada.platform.durations import parse_duration
from cicada.platform.modules import ExportRegistry
from cicada.records.app.errors import ReminderRejectedError
from cicada.records.app.ports import LinkedReminder, ScheduledReminder
from cicada.records.domain.model import ReminderIntent
from cicada.reminders.app.cancel_reminders_for_record import CancelRemindersForRecord
from cicada.reminders.app.create_reminder import CreateReminder, CreateReminderCommand
from cicada.reminders.app.list_reminders import ListReminders
from cicada.reminders.app.ports import ReminderQuery
from cicada.reminders.app.preview_reminder import PreviewReminder, PreviewReminderQuery
from cicada.reminders.domain.errors import ReminderError

logger = logging.getLogger(__name__)

REMINDERS_MODULE = "reminders"
MAX_TITLE_CHARS = 200
MAX_NOTE_CHARS = 2000
LOOKUP_PAGE_SIZE = 100


class RemindersGateway:
    """创建、取消、查询由记录识别出的提醒（``source='capture'``）。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    def _export[T](self, name: str, expected: type[T]) -> T | None:
        value = self._exports.get(REMINDERS_MODULE, name)
        return value if isinstance(value, expected) else None

    async def schedule(self, intent: ReminderIntent, source_record_id: int) -> ScheduledReminder:
        """创建提醒。

        Raises:
            ReminderRejectedError: reminders 校验不通过或不可用。
        """
        create = self._export("create_reminder", CreateReminder)
        if create is None:
            raise ReminderRejectedError("提醒服务不可用")
        try:
            advance = tuple(parse_duration(v) for v in intent.advance)
        except ValueError as err:
            raise ReminderRejectedError(str(err)) from err
        command = CreateReminderCommand(
            title=intent.title[:MAX_TITLE_CHARS],
            fire_at=intent.fire_at,
            note=intent.note[:MAX_NOTE_CHARS] or None,
            rrule=intent.rrule,
            source="capture",
            source_record_id=source_record_id,
            advance=advance,
        )
        try:
            view = await create(command)
        except ReminderError as err:
            raise ReminderRejectedError(str(err)) from err
        return ScheduledReminder(
            reminder_id=view.id,
            title=view.title,
            fire_at=view.fire_at,
            rrule=view.rrule,
            status=view.status,
            next_fire_at=view.next_fire_at,
        )

    async def cancel_for_record(self, record_id: int) -> int:
        """取消由这条记录识别出、还没触发的提醒。"""
        cancel = self._export("cancel_reminders_for_record", CancelRemindersForRecord)
        if cancel is None:
            logger.warning("reminders 不可用，记录 %s 的提醒没有取消", record_id)
            return 0
        return await cancel(record_id)

    async def first_fire_times(self, intents: Sequence[ReminderIntent]) -> list[datetime | None]:
        """按 reminders 新建提醒的规则算出第一次提醒的时间（不创建）。"""
        preview = self._export("preview_reminder", PreviewReminder)
        if preview is None:
            return [None] * len(intents)
        return await preview(
            [PreviewReminderQuery(fire_at=i.fire_at, rrule=i.rrule) for i in intents]
        )

    async def for_records(self, record_ids: Sequence[int]) -> dict[int, list[LinkedReminder]]:
        """按记录查提醒的当前状态。"""
        list_reminders = self._export("list_reminders", ListReminders)
        if list_reminders is None:
            return {}
        found: dict[int, list[LinkedReminder]] = {}
        for record_id in dict.fromkeys(record_ids):
            page = await list_reminders(
                ReminderQuery(source_record_id=record_id, page=1, page_size=LOOKUP_PAGE_SIZE)
            )
            if page.items:
                found[record_id] = [
                    LinkedReminder(
                        reminder_id=r.id,
                        title=r.title,
                        status=r.status,
                        fire_at=r.fire_at,
                        next_fire_at=r.next_fire_at,
                        rrule=r.rrule,
                    )
                    for r in page.items
                ]
        return found
