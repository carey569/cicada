"""reminders 模块的组装：路由、截止时间来源、错误码、导出的用例。

依赖 notifications 导出的 ``send_notification``，所以 notifications 必须先构建。

导出（``ctx.exports`` 里模块名 ``reminders``），供 assistant 的 ``ReminderBook``、records 的
``ReminderScheduler`` 适配器调用（结果都是 ``app.views`` 里的 frozen dataclass）：

- ``create_reminder``：``CreateReminder``，``await (CreateReminderCommand) -> ReminderView``
- ``preview_reminder``：``PreviewReminder``，``await (Sequence[PreviewReminderQuery]) -> list[datetime | None]``
- ``update_reminder``：``UpdateReminder``，``await (UpdateReminderCommand) -> ReminderView``
- ``cancel_reminder``：``CancelReminder``，``await (CancelReminderCommand) -> ReminderView``
- ``list_reminders``：``ListReminders``，``await (ReminderQuery) -> ReminderPage``
- ``get_reminder``：``GetReminder``，``await (reminder_id: int) -> ReminderDetail``
- ``complete_reminder``：``CompleteReminder``，``await (CompleteReminderCommand) -> ReminderView``
- ``snooze_reminder``：``SnoozeReminder``，``await (SnoozeReminderCommand) -> ReminderView``
- ``cancel_reminders_for_record``：``CancelRemindersForRecord``，``await (record_id: int) -> int``
"""

from pydantic_settings import BaseSettings, SettingsConfigDict

from cicada.platform.modules import BuildContext, DomainModule, ModuleBuilder
from cicada.reminders.adapters.api.errors import ERROR_CODES
from cicada.reminders.adapters.api.router import build_router
from cicada.reminders.adapters.db.uow import RemindersUnitOfWork
from cicada.reminders.adapters.export import RemindersDump
from cicada.reminders.adapters.notifications import NotificationsNotifier
from cicada.reminders.adapters.rrule import DateutilRecurrenceCalculator
from cicada.reminders.adapters.worker import RemindersSource
from cicada.reminders.app.cancel_reminder import CancelReminder
from cicada.reminders.app.cancel_reminders_for_record import CancelRemindersForRecord
from cicada.reminders.app.complete_reminder import CompleteReminder
from cicada.reminders.app.create_reminder import CreateReminder
from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.app.get_reminder import GetReminder
from cicada.reminders.app.list_reminders import ListReminders
from cicada.reminders.app.next_due_time import NextDueTime
from cicada.reminders.app.ports import Clock, Notifier
from cicada.reminders.app.preview_reminder import PreviewReminder
from cicada.reminders.app.snooze_reminder import SnoozeReminder
from cicada.reminders.app.update_reminder import UpdateReminder
from cicada.reminders.domain.snooze import SnoozeHours

MODULE_NAME = "reminders"


class RemindersSettings(BaseSettings):
    """reminders 自己的配置（环境变量前缀 ``CICADA_REMINDER_``）。"""

    model_config = SettingsConfigDict(
        env_prefix="CICADA_REMINDER_", env_file=".env", extra="ignore"
    )

    morning_hour: int = 9
    """「明天早上」推迟到几点。"""
    evening_hour: int = 20
    """「今晚」推迟到几点。"""


def make_builder(
    *,
    settings: RemindersSettings | None = None,
    clock: Clock | None = None,
    notifier: Notifier | None = None,
) -> ModuleBuilder:
    """返回 ``build`` 函数；测试可以替换时钟和通知发送。"""

    def build(ctx: BuildContext) -> DomainModule:
        cfg = settings or RemindersSettings()
        clk = clock or ctx.clock

        def uow() -> RemindersUnitOfWork:
            return RemindersUnitOfWork(ctx.database.session_factory)

        recurrence = DateutilRecurrenceCalculator()
        create = CreateReminder(uow, clk, recurrence, ctx.settings_store)
        preview = PreviewReminder(clk, recurrence, ctx.settings_store)
        update = UpdateReminder(uow, clk, recurrence)
        cancel = CancelReminder(uow, clk)
        list_reminders = ListReminders(uow)
        get = GetReminder(uow)
        complete = CompleteReminder(uow, clk)
        snooze = SnoozeReminder(
            uow, clk, SnoozeHours(morning=cfg.morning_hour, evening=cfg.evening_hour)
        )
        cancel_for_record = CancelRemindersForRecord(uow, clk)
        fire_due = FireDueReminders(uow, recurrence, notifier or NotificationsNotifier(ctx.exports))
        return DomainModule(
            name=MODULE_NAME,
            routers=[
                build_router(
                    create=create,
                    update=update,
                    get=get,
                    list_reminders=list_reminders,
                    complete=complete,
                    snooze=snooze,
                    cancel=cancel,
                )
            ],
            deadline_sources=[RemindersSource(fire_due, NextDueTime(uow))],
            error_codes=ERROR_CODES,
            exports={
                "create_reminder": create,
                "preview_reminder": preview,
                "update_reminder": update,
                "cancel_reminder": cancel,
                "list_reminders": list_reminders,
                "get_reminder": get,
                "complete_reminder": complete,
                "snooze_reminder": snooze,
                "cancel_reminders_for_record": cancel_for_record,
                "data_export.dump": RemindersDump(ctx.database.session_factory),
            },
        )

    return build


def build(ctx: BuildContext) -> DomainModule:
    """``MODULE_BUILDERS`` 用的构建函数。"""
    return make_builder()(ctx)
