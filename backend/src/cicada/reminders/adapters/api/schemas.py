"""提醒接口的请求、响应模型及转换函数。"""

from datetime import datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, AwareDatetime, ConfigDict, Field, model_validator

from cicada.platform.api import ApiModel
from cicada.platform.durations import format_duration, parse_duration
from cicada.reminders.app.create_reminder import CreateReminderCommand
from cicada.reminders.app.snooze_reminder import SnoozeReminderCommand
from cicada.reminders.app.update_reminder import UNSET, UpdateReminderCommand
from cicada.reminders.app.views import ReminderDetail, ReminderFireView, ReminderView
from cicada.reminders.domain.model import NOTE_MAX_LENGTH, TITLE_MAX_LENGTH

ID_PATTERN = r"^[1-9][0-9]{0,17}$"
RRULE_MAX_LENGTH = 500
TIMEZONE_MAX_LENGTH = 64

type Title = Annotated[str, Field(min_length=1, max_length=TITLE_MAX_LENGTH, description="标题")]
type Note = Annotated[str, Field(max_length=NOTE_MAX_LENGTH, description="备注")]
type RRule = Annotated[
    str,
    Field(
        max_length=RRULE_MAX_LENGTH,
        description="RFC 5545 的 RRULE（不带 RRULE: 前缀），如 FREQ=WEEKLY;BYDAY=MO",
    ),
]
type TimezoneName = Annotated[
    str, Field(min_length=1, max_length=TIMEZONE_MAX_LENGTH, description="IANA 时区名")
]


def _check_duration(value: str) -> str:
    parse_duration(value)  # ValueError → 422
    return value


type Duration = Annotated[
    str,
    Field(max_length=32, description="ISO 8601 时长：P30D、P1W、PT2H、PT30M（不接受年和月）"),
    AfterValidator(_check_duration),
]
type Advance = Annotated[
    list[Duration],
    Field(max_length=5, description='提前提醒，每一次计划时间之前各提醒一次，如 ["P30D", "P7D"]'),
]


def _durations(values: list[str] | None) -> tuple[timedelta, ...]:
    return tuple(parse_duration(v) for v in values or ())


type FireIdText = Annotated[
    str, Field(pattern=ID_PATTERN, description="触发记录 ID（推送 data.fireId）")
]


def _id(value: int | None) -> str | None:
    return None if value is None else str(value)


class ReminderOut(ApiModel):
    """一条提醒。时间都是 UTC，前端用 ``timezone`` 显示当地时间。"""

    id: str
    title: str
    note: str | None
    status: Literal["active", "fired", "missed", "done", "cancelled"]
    timezone: str
    fire_at: datetime = Field(description="计划时间；重复提醒是第一次（DTSTART）")
    rrule: str | None
    recurrence_label: str | None = Field(description="重复规则的中文描述，如「每周一 09:30」")
    due_at: datetime | None = Field(description="当前这一次的计划时间")
    next_fire_at: datetime | None = Field(
        description="下一次正式提醒的时间（含推迟，不含提前提醒）；只在 active 时有值"
    )
    advance: list[str] = Field(description="提前提醒（ISO 8601 时长），从早到晚，如 P30D、P7D")
    advance_label: str | None = Field(description="提前提醒的中文描述，如「提前 30 天、1 周」")
    next_notice_at: datetime | None = Field(description="下一次提前提醒的时间；没有时为空")
    snooze_until: datetime | None
    last_fired_at: datetime | None
    source: Literal["chat", "capture", "manual"]
    source_record_id: str | None
    source_message_id: str | None
    fire_count: int
    snooze_count: int
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None

    @classmethod
    def from_view(cls, view: ReminderView) -> Self:
        """结果对象 → 响应。"""
        return cls.model_validate(
            {
                "id": str(view.id),
                "title": view.title,
                "note": view.note,
                "status": view.status,
                "timezone": view.timezone,
                "fire_at": view.fire_at,
                "rrule": view.rrule,
                "recurrence_label": view.recurrence_label,
                "due_at": view.due_at,
                "next_fire_at": view.next_fire_at,
                "advance": [format_duration(a) for a in view.advance],
                "advance_label": view.advance_label,
                "next_notice_at": view.next_notice_at,
                "snooze_until": view.snooze_until,
                "last_fired_at": view.last_fired_at,
                "source": view.source,
                "source_record_id": _id(view.source_record_id),
                "source_message_id": _id(view.source_message_id),
                "fire_count": view.fire_count,
                "snooze_count": view.snooze_count,
                "completed_at": view.completed_at,
                "cancelled_at": view.cancelled_at,
                "created_at": view.created_at,
                "updated_at": view.updated_at,
            }
        )


class ReminderFireOut(ApiModel):
    """一次触发记录。"""

    id: str
    kind: Literal["scheduled", "snoozed", "missed", "advance"]
    occurrence_at: datetime
    lead_seconds: int = Field(description="提前提醒提前了多少秒；其它为 0")
    fired_at: datetime
    late_seconds: int
    skipped_count: int
    delivery_status: Literal["pending", "sent", "failed", "skipped"]
    ack_action: Literal["complete", "snooze"] | None
    acked_at: datetime | None

    @classmethod
    def from_view(cls, view: ReminderFireView) -> Self:
        """结果对象 → 响应。"""
        return cls.model_validate(
            {
                "id": str(view.id),
                "kind": view.kind,
                "occurrence_at": view.occurrence_at,
                "fired_at": view.fired_at,
                "late_seconds": view.late_seconds,
                "skipped_count": view.skipped_count,
                "delivery_status": view.delivery_status,
                "ack_action": view.ack_action,
                "acked_at": view.acked_at,
                "lead_seconds": view.lead_seconds,
            }
        )


class ReminderDetailOut(ReminderOut):
    """提醒详情：加最近 10 次触发记录（新的在前）。"""

    fires: list[ReminderFireOut]

    @classmethod
    def from_detail(cls, detail: ReminderDetail) -> "ReminderDetailOut":
        """结果对象 → 响应。"""
        base = ReminderOut.from_view(detail.reminder).model_dump()
        base["fires"] = [ReminderFireOut.from_view(f) for f in detail.fires]
        return cls.model_validate(base)


class CreateReminderIn(ApiModel):
    """新建提醒（提醒页手动新建，``source = manual``）。"""

    title: Title
    fire_at: AwareDatetime = Field(description="带时区；重复提醒时是第一次")
    note: Note | None = None
    rrule: RRule | None = None
    timezone: TimezoneName | None = Field(None, description="为空时用用户时区")
    advance: Advance | None = None

    def to_command(self) -> CreateReminderCommand:
        """转换为命令。"""
        return CreateReminderCommand(
            title=self.title,
            fire_at=self.fire_at,
            note=self.note,
            rrule=self.rrule or None,
            timezone=self.timezone,
            source="manual",
            advance=_durations(self.advance),
        )


class UpdateReminderIn(ApiModel):
    """修改提醒（PATCH：只改传了的字段）。``rrule: null`` 表示改成单次提醒（须同时给出 ``fireAt``）；
    ``note: null`` 表示清空备注；``advance: null`` 或 ``[]`` 表示去掉提前提醒。"""

    title: Title | None = None
    note: Note | None = None
    fire_at: AwareDatetime | None = None
    rrule: RRule | None = None
    timezone: TimezoneName | None = None
    advance: Advance | None = None

    @model_validator(mode="after")
    def _no_null_required(self) -> Self:
        for name, alias in (("title", "title"), ("fire_at", "fireAt"), ("timezone", "timezone")):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{alias} 不能为 null")
        return self

    def to_command(self, reminder_id: int) -> UpdateReminderCommand:
        """转换为命令（没传的字段保持 UNSET）。"""
        given = self.model_fields_set
        return UpdateReminderCommand(
            reminder_id=reminder_id,
            title=self.title if "title" in given and self.title is not None else UNSET,
            note=self.note if "note" in given else UNSET,
            fire_at=self.fire_at if "fire_at" in given and self.fire_at is not None else UNSET,
            rrule=(self.rrule or None) if "rrule" in given else UNSET,
            timezone=self.timezone if "timezone" in given and self.timezone is not None else UNSET,
            advance=_durations(self.advance) if "advance" in given else UNSET,
        )


class CompleteReminderIn(ApiModel):
    """完成；从通知按钮来时带 ``fireId``。"""

    model_config = ConfigDict(coerce_numbers_to_str=True)

    fire_id: FireIdText | None = None


class SnoozeReminderIn(ApiModel):
    """推迟。"""

    model_config = ConfigDict(coerce_numbers_to_str=True)

    option: Literal["10m", "1h", "tonight", "tomorrow-morning", "custom"] = Field(
        description="10m、1h、tonight（今晚）、tomorrow-morning（明天早上）、custom（用 until）"
    )
    until: AwareDatetime | None = Field(None, description="option=custom 时必填")
    fire_id: FireIdText | None = None

    def to_command(self, reminder_id: int) -> SnoozeReminderCommand:
        """转换为命令。"""
        return SnoozeReminderCommand(
            reminder_id=reminder_id,
            option=self.option,
            until=self.until,
            fire_id=None if self.fire_id is None else int(self.fire_id),
        )
