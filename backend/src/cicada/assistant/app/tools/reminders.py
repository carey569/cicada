"""提醒相关的四个工具：``list_reminders``（只读）、``create_reminder``、``update_reminder``、
``cancel_reminder``（写）。校验（时间在过去、RRULE 不合法等）由 reminders 负责，错误原样返回给模型改正。
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from ...domain.model import ReminderRef
from ..kernel.context import TurnContext
from ..kernel.tools import (
    OMITTED,
    Doc,
    Length,
    Nullable,
    Omitted,
    Pattern,
    Range,
    ToolArgumentError,
    ToolPermission,
    ToolResult,
    ToolSpec,
    make_tool,
)
from ..ports import KEEP, Keep, ReminderBook, ReminderChanges, ReminderView
from ..timefmt import local_minute

ID_PATTERN = "^[0-9]+$"


@dataclass(frozen=True)
class ListRemindersArgs:
    """``list_reminders`` 的参数。"""

    status: Annotated[
        Literal["open", "done", "cancelled", "all"],
        Doc("open 表示还没完成的（包括已经响过、还没点完成的）"),
    ] = "open"
    start: Annotated[datetime | None, Doc("只列这个时间之后触发的")] = None
    end: Annotated[datetime | None, Doc("只列这个时间之前触发的")] = None
    limit: Annotated[int, Range(1, 50)] = 20


@dataclass(frozen=True)
class CreateReminderArgs:
    """``create_reminder`` 的参数。"""

    title: Annotated[str, Doc("提醒内容，简短"), Length(1, 100)]
    fire_at: Annotated[datetime, Doc("第一次提醒的时间，带时区偏移，如 2026-12-08T09:00:00+08:00")]
    rrule: Annotated[
        str | None,
        Doc(
            "重复规则（RFC 5545，不带 RRULE: 前缀），如 FREQ=WEEKLY;BYDAY=MO；"
            "农历加 RSCALE=CHINESE，如 FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=2；"
            "不重复就不填"
        ),
        Length(max=200),
    ] = None
    note: Annotated[str | None, Doc("补充说明"), Length(max=500)] = None


@dataclass(frozen=True)
class UpdateReminderArgs:
    """``update_reminder`` 的参数：除 ``id`` 外至少要有一个字段。"""

    id: Annotated[str, Pattern(ID_PATTERN)]
    title: Annotated[str | None, Length(1, 100)] = None
    fire_at: Annotated[datetime | None, Doc("新的下一次提醒时间，带时区偏移")] = None
    rrule: Annotated[
        str | Omitted | None,
        Nullable(),
        Length(max=200),
        Doc("新的重复规则；传 null 表示改为不重复"),
    ] = OMITTED
    note: Annotated[str | Omitted | None, Nullable(), Length(max=500)] = OMITTED


@dataclass(frozen=True)
class CancelReminderArgs:
    """``cancel_reminder`` 的参数。"""

    id: Annotated[str, Pattern(ID_PATTERN)]


def reminder_payload(view: ReminderView, timezone: str) -> dict[str, object]:
    """``create_reminder`` / ``update_reminder`` 的结果。"""
    next_fire = view.next_fire_at
    return {
        "id": view.reminder_id,
        "title": view.title,
        "nextFireAt": None if next_fire is None else local_minute(next_fire, timezone),
        "rrule": view.rrule,
        "status": view.status,
    }


def reminder_ref(view: ReminderView) -> ReminderRef:
    """``reminder`` 事件的内容。"""
    return ReminderRef(
        reminder_id=view.reminder_id,
        title=view.title,
        next_fire_at=view.next_fire_at or view.fire_at,
        rrule=view.rrule,
    )


def list_reminders_tool(book: ReminderBook) -> ToolSpec:
    """``list_reminders``。"""

    async def handle(turn: TurnContext, args: ListRemindersArgs) -> ToolResult:
        views = await book.list(args.status, args.start, args.end, args.limit)
        items: list[object] = [
            {
                "id": v.reminder_id,
                "title": v.title,
                "note": v.note,
                "nextFireAt": None
                if v.next_fire_at is None
                else local_minute(v.next_fire_at, turn.timezone),
                "rrule": v.rrule,
                "status": v.status,
            }
            for v in views
        ]
        return ToolResult(payload={"reminders": items})

    return make_tool(
        name="list_reminders",
        description="列出提醒。修改或取消提醒前，如果不确定是哪一条，先用它查。",
        args_type=ListRemindersArgs,
        permission=ToolPermission.READ,
        label=lambda a: "正在查看提醒",
        fallback_label="正在查看提醒",
        handler=handle,
    )


def create_reminder_tool(book: ReminderBook) -> ToolSpec:
    """``create_reminder``：``source_message_id`` 是本步助手消息的 ID。"""

    async def handle(turn: TurnContext, args: CreateReminderArgs) -> ToolResult:
        view = await book.create(
            args.title,
            args.fire_at,
            args.rrule,
            args.note,
            source_message_id=str(turn.last_assistant_id),
        )
        return ToolResult(
            payload=reminder_payload(view, turn.timezone), reminder_changes=(reminder_ref(view),)
        )

    return make_tool(
        name="create_reminder",
        description=(
            "创建提醒。只在用户明确要求提醒时使用。fire_at 是第一次提醒的时间；重复提醒再填 rrule。"
        ),
        args_type=CreateReminderArgs,
        permission=ToolPermission.WRITE_OWN,
        label=lambda a: f"正在创建提醒：{a.title}",
        fallback_label="正在创建提醒",
        handler=handle,
    )


def update_reminder_tool(book: ReminderBook) -> ToolSpec:
    """``update_reminder``。"""

    async def handle(turn: TurnContext, args: UpdateReminderArgs) -> ToolResult:
        rrule: str | Keep | None = KEEP if isinstance(args.rrule, Omitted) else args.rrule
        note: str | Keep | None = KEEP if isinstance(args.note, Omitted) else args.note
        changes = ReminderChanges(
            title=KEEP if args.title is None else args.title,
            fire_at=KEEP if args.fire_at is None else args.fire_at,
            rrule=rrule,
            note=note,
        )
        if all(
            isinstance(v, Keep)
            for v in (changes.title, changes.fire_at, changes.rrule, changes.note)
        ):
            raise ToolArgumentError("除 id 外至少要给出 title、fire_at、rrule、note 中的一个")
        view = await book.update(args.id, changes)
        return ToolResult(
            payload=reminder_payload(view, turn.timezone), reminder_changes=(reminder_ref(view),)
        )

    return make_tool(
        name="update_reminder",
        description="修改一条提醒的内容、时间或重复规则。推迟提醒也用它改 fire_at。",
        args_type=UpdateReminderArgs,
        permission=ToolPermission.WRITE_OWN,
        label=lambda a: f"正在修改提醒 #{a.id}",
        fallback_label="正在修改提醒",
        handler=handle,
    )


def cancel_reminder_tool(book: ReminderBook) -> ToolSpec:
    """``cancel_reminder``：取消不发 ``reminder`` 事件（事件没有状态字段）。"""

    async def handle(turn: TurnContext, args: CancelReminderArgs) -> ToolResult:
        view = await book.cancel(args.id)
        return ToolResult(
            payload={"id": view.reminder_id, "title": view.title, "status": view.status}
        )

    return make_tool(
        name="cancel_reminder",
        description="取消一条提醒。只在用户明确要求时使用；不确定是哪一条时先查再问。",
        args_type=CancelReminderArgs,
        permission=ToolPermission.WRITE_OWN,
        label=lambda a: f"正在取消提醒 #{a.id}",
        fallback_label="正在取消提醒",
        handler=handle,
    )
