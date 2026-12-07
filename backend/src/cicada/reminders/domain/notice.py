"""提醒到点时推送的标题和正文（详细设计 §4.10）。"""

from dataclasses import dataclass
from datetime import timedelta
from zoneinfo import ZoneInfo

from .model import LATE_NOTE_AFTER, Reminder, ReminderFire
from .recurrence_label import describe_recurrence

TITLE_MAX_CHARS = 60
BODY_MAX_CHARS = 200
_SEPARATOR = " · "


@dataclass(frozen=True)
class NoticeText:
    """推送的标题和正文。"""

    title: str
    body: str


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def describe_lateness(late: timedelta) -> str | None:
    """迟到超过 2 分钟时的说明：「迟到 5 分钟」「迟到 3 小时 0 分钟」。"""
    if late <= LATE_NOTE_AFTER:
        return None
    minutes = int(late.total_seconds() // 60)
    if minutes <= 60:
        return f"迟到 {minutes} 分钟"
    return f"迟到 {minutes // 60} 小时 {minutes % 60} 分钟"


def reminder_notice(reminder: Reminder, fire: ReminderFire) -> NoticeText:
    """组装提醒推送的标题和正文。"""
    local = fire.occurrence_at.astimezone(ZoneInfo(reminder.timezone))
    segments = [f"{local:%H:%M}"]
    late = describe_lateness(timedelta(seconds=fire.late_seconds))
    if late:
        segments.append(late)
    label = describe_recurrence(reminder.rrule, reminder.anchor_at, reminder.timezone)
    if label:
        segments.append(label)
    if reminder.source_record_id is not None:
        segments.append(f"来自记录 #{reminder.source_record_id}")
    return NoticeText(
        title=_truncate(f"提醒：{reminder.title}", TITLE_MAX_CHARS),
        body=_truncate(_SEPARATOR.join(segments), BODY_MAX_CHARS),
    )


def missed_summary_notice(count: int) -> NoticeText:
    """停机恢复后错过提醒的汇总。"""
    return NoticeText(
        title=f"停机期间错过了 {count} 个提醒",
        body="打开提醒页查看并处理错过的提醒",
    )
