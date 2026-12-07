"""reminders 领域异常 → (HTTP 状态, 错误码)。"""

from cicada.reminders.domain.errors import (
    InvalidRecurrenceError,
    InvalidReminderError,
    ReminderInPastError,
    ReminderNotActiveError,
    ReminderNotFoundError,
)

ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    ReminderNotFoundError: (404, "REMINDER_NOT_FOUND"),
    ReminderInPastError: (400, "REMINDER_IN_PAST"),
    InvalidRecurrenceError: (400, "REMINDER_INVALID_RRULE"),
    ReminderNotActiveError: (409, "REMINDER_NOT_ACTIVE"),
    InvalidReminderError: (400, "INVALID_ARGUMENT"),
}
