"""reminders 领域异常。错误码在 ``adapters/api/errors.py`` 登记。"""


class ReminderError(Exception):
    """reminders 领域异常的基类。"""


class ReminderNotFoundError(ReminderError):
    """提醒不存在。"""

    def __init__(self, reminder_id: int, message: str | None = None) -> None:
        super().__init__(message or f"提醒 {reminder_id} 不存在")
        self.reminder_id = reminder_id


class ReminderFireNotFoundError(ReminderNotFoundError):
    """触发记录不存在，或者不属于这个提醒（沿用 ``REMINDER_NOT_FOUND``）。"""

    def __init__(self, reminder_id: int, fire_id: int) -> None:
        super().__init__(reminder_id, f"提醒 {reminder_id} 没有第 {fire_id} 次触发记录")
        self.fire_id = fire_id


class ReminderInPastError(ReminderError):
    """单次提醒的时间早于现在 60 秒以上；或重复规则已经没有未来的次数。"""


class InvalidRecurrenceError(ReminderError):
    """重复规则不合法；消息写明原因（如「间隔不能小于 1 分钟」）。"""


class ReminderNotActiveError(ReminderError):
    """当前状态不允许这个操作（已完成、已取消；单次提醒还没到点就推迟等）。"""


class InvalidReminderError(ReminderError):
    """参数不合法（标题长度、时间没带时区、时区名无效、推迟时间超出范围等），对应 ``INVALID_ARGUMENT``。"""
