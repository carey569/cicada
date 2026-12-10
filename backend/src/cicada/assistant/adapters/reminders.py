"""``ReminderBook`` 的实现：调用 reminders 模块导出的用例（``source = 'chat'``）。

reminders 的领域异常转换成 ``ToolDomainError``，错误码与 reminders 接口一致（``REMINDER_IN_PAST``、
``REMINDER_INVALID_RRULE``、``REMINDER_NOT_FOUND``、``REMINDER_NOT_ACTIVE``、``INVALID_ARGUMENT``），
原样作为工具错误结果交给模型改正。``open`` 映射为提醒状态 ``active`` + ``fired`` + ``missed``（还没完成的）。
导出在调用时才查找，对模块构建顺序没有要求。
"""

from datetime import datetime, timedelta

from cicada.assistant.app.kernel.tools import ToolDomainError
from cicada.assistant.app.ports import (
    Keep,
    ReminderChanges,
    ReminderStatusFilter,
    ReminderView,
)
from cicada.platform.durations import format_duration, parse_duration
from cicada.platform.modules import ExportRegistry, MissingExportError
from cicada.reminders.app.cancel_reminder import CancelReminder, CancelReminderCommand
from cicada.reminders.app.create_reminder import CreateReminder, CreateReminderCommand
from cicada.reminders.app.list_reminders import ListReminders
from cicada.reminders.app.ports import ReminderQuery
from cicada.reminders.app.update_reminder import UNSET, UpdateReminder, UpdateReminderCommand
from cicada.reminders.app.views import ReminderView as RemindersView
from cicada.reminders.domain.errors import (
    InvalidRecurrenceError,
    InvalidReminderError,
    ReminderError,
    ReminderInPastError,
    ReminderNotActiveError,
    ReminderNotFoundError,
)
from cicada.reminders.domain.model import ReminderStatus

MODULE = "reminders"
STATUSES: dict[ReminderStatusFilter, tuple[ReminderStatus, ...]] = {
    "open": (ReminderStatus.ACTIVE, ReminderStatus.FIRED, ReminderStatus.MISSED),
    "done": (ReminderStatus.DONE,),
    "cancelled": (ReminderStatus.CANCELLED,),
    "all": (),
}
_ERROR_CODES: tuple[tuple[type[ReminderError], str], ...] = (
    (ReminderInPastError, "REMINDER_IN_PAST"),
    (InvalidRecurrenceError, "REMINDER_INVALID_RRULE"),
    (ReminderNotFoundError, "REMINDER_NOT_FOUND"),
    (ReminderNotActiveError, "REMINDER_NOT_ACTIVE"),
    (InvalidReminderError, "INVALID_ARGUMENT"),
)


def _domain_error(err: ReminderError) -> ToolDomainError:
    for exc_type, code in _ERROR_CODES:
        if isinstance(err, exc_type):
            return ToolDomainError(code, str(err))
    return ToolDomainError("REMINDER_ERROR", str(err))


def _view(view: RemindersView) -> ReminderView:
    return ReminderView(
        reminder_id=str(view.id),
        title=view.title,
        note=view.note,
        status=view.status,
        fire_at=view.fire_at,
        next_fire_at=view.next_fire_at,
        rrule=view.rrule,
        advance=tuple(format_duration(a) for a in view.advance),
        next_notice_at=view.next_notice_at,
        notices=()
        if view.status != "active" or view.due_at is None
        else tuple((format_duration(a), view.due_at - a) for a in view.advance),
    )


def _durations(values: tuple[str, ...]) -> tuple[timedelta, ...]:
    try:
        return tuple(parse_duration(v) for v in values)
    except ValueError as err:
        raise ToolDomainError("INVALID_ARGUMENT", str(err)) from err


class RemindersAdapter:
    """``ReminderBook``。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    def _require[T](self, name: str, expected: type[T]) -> T:
        try:
            return self._exports.require(MODULE, name, expected)
        except MissingExportError as err:
            raise ToolDomainError("REMINDERS_UNAVAILABLE", "提醒功能暂时不可用") from err

    async def create(
        self,
        title: str,
        fire_at: datetime,
        rrule: str | None,
        note: str | None,
        source_message_id: str,
        advance: tuple[str, ...] = (),
    ) -> ReminderView:
        """新建提醒（``source = 'chat'``）。"""
        create = self._require("create_reminder", CreateReminder)
        leads = _durations(advance)
        try:
            view = await create(
                CreateReminderCommand(
                    title=title,
                    fire_at=fire_at,
                    note=note,
                    rrule=rrule,
                    source="chat",
                    source_message_id=int(source_message_id)
                    if source_message_id.isdigit()
                    else None,
                    advance=leads,
                )
            )
        except ReminderError as err:
            raise _domain_error(err) from err
        return _view(view)

    async def list(
        self,
        status: ReminderStatusFilter,
        start: datetime | None,
        end: datetime | None,
        limit: int,
    ) -> list[ReminderView]:
        """按状态和触发时间范围列出。"""
        list_reminders = self._require("list_reminders", ListReminders)
        try:
            page = await list_reminders(
                ReminderQuery(
                    statuses=STATUSES[status],
                    due_from=start,
                    due_to=end,
                    page=1,
                    page_size=limit,
                )
            )
        except ReminderError as err:
            raise _domain_error(err) from err
        return [_view(v) for v in page.items]

    async def update(self, reminder_id: str, changes: ReminderChanges) -> ReminderView:
        """修改（只改给出的字段）。"""
        update = self._require("update_reminder", UpdateReminder)
        command = UpdateReminderCommand(
            reminder_id=int(reminder_id),
            title=UNSET if isinstance(changes.title, Keep) else changes.title,
            fire_at=UNSET if isinstance(changes.fire_at, Keep) else changes.fire_at,
            rrule=UNSET if isinstance(changes.rrule, Keep) else changes.rrule,
            note=UNSET if isinstance(changes.note, Keep) else changes.note,
            advance=UNSET if isinstance(changes.advance, Keep) else _durations(changes.advance),
        )
        try:
            view = await update(command)
        except ReminderError as err:
            raise _domain_error(err) from err
        return _view(view)

    async def cancel(self, reminder_id: str) -> ReminderView:
        """取消（``reason = 'chat'``）。"""
        cancel = self._require("cancel_reminder", CancelReminder)
        try:
            view = await cancel(CancelReminderCommand(reminder_id=int(reminder_id), reason="chat"))
        except ReminderError as err:
            raise _domain_error(err) from err
        return _view(view)
