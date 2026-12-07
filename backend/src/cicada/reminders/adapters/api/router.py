"""提醒接口：``/api/v1/reminders``。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Path, Query, status
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime

from cicada.platform.api import ApiError, ApiResponse, Page, PageParams, ok, page_params
from cicada.reminders.app.cancel_reminder import CancelReminder, CancelReminderCommand
from cicada.reminders.app.complete_reminder import CompleteReminder, CompleteReminderCommand
from cicada.reminders.app.create_reminder import CreateReminder
from cicada.reminders.app.get_reminder import GetReminder
from cicada.reminders.app.list_reminders import ListReminders
from cicada.reminders.app.ports import ReminderQuery
from cicada.reminders.app.snooze_reminder import SnoozeReminder
from cicada.reminders.app.update_reminder import UpdateReminder
from cicada.reminders.domain.model import ReminderStatus

from .schemas import (
    CompleteReminderIn,
    CreateReminderIn,
    ReminderDetailOut,
    ReminderOut,
    SnoozeReminderIn,
    UpdateReminderIn,
)

_MAX_ID = 2**63 - 1
type ReminderIdPath = Annotated[int, Path(ge=1, le=_MAX_ID, description="提醒 ID")]


def _parse_statuses(raw: str | None) -> tuple[ReminderStatus, ...]:
    if raw is None or not raw.strip():
        return ()
    values = [part.strip() for part in raw.split(",") if part.strip()]
    try:
        return tuple(ReminderStatus(v) for v in values)
    except ValueError as err:
        raise ApiError(
            400,
            "INVALID_ARGUMENT",
            "status 只能是 active、fired、missed、done、cancelled（逗号分隔）",
            details={"errors": [{"field": "query.status", "message": str(err)}]},
        ) from err


def build_router(
    *,
    create: CreateReminder,
    update: UpdateReminder,
    get: GetReminder,
    list_reminders: ListReminders,
    complete: CompleteReminder,
    snooze: SnoozeReminder,
    cancel: CancelReminder,
) -> APIRouter:
    """创建路由（用例由 ``module.build`` 注入）。"""
    router = APIRouter(prefix="/reminders", tags=["reminders"])

    @router.get("", summary="提醒列表", response_model=ApiResponse[Page[ReminderOut]])
    async def list_all(
        params: Annotated[PageParams, Depends(page_params)],
        group: Annotated[
            Literal["upcoming", "recurring", "attention", "history"] | None,
            Query(description="提醒页分组"),
        ] = None,
        status_filter: Annotated[
            str | None, Query(alias="status", description="状态，逗号分隔")
        ] = None,
        due_from: Annotated[
            AwareDatetime | None, Query(alias="dueFrom", description="有效时间不早于")
        ] = None,
        due_to: Annotated[
            AwareDatetime | None, Query(alias="dueTo", description="有效时间早于")
        ] = None,
        source_record_id: Annotated[
            int | None, Query(alias="sourceRecordId", ge=1, le=_MAX_ID, description="来源记录")
        ] = None,
    ) -> JSONResponse:
        page = await list_reminders(
            ReminderQuery(
                group=group,
                statuses=_parse_statuses(status_filter),
                due_from=due_from,
                due_to=due_to,
                source_record_id=source_record_id,
                page=params.page,
                page_size=params.page_size,
            )
        )
        return ok(
            Page[ReminderOut](
                items=[ReminderOut.from_view(v) for v in page.items],
                total=page.total,
                page=page.page,
                page_size=page.page_size,
            )
        )

    @router.post(
        "",
        summary="新建提醒",
        response_model=ApiResponse[ReminderOut],
        status_code=status.HTTP_201_CREATED,
    )
    async def create_one(body: CreateReminderIn) -> JSONResponse:
        view = await create(body.to_command())
        return ok(ReminderOut.from_view(view), status_code=201)

    @router.get(
        "/{reminder_id}",
        summary="提醒详情（含最近 10 次触发）",
        response_model=ApiResponse[ReminderDetailOut],
    )
    async def get_one(reminder_id: ReminderIdPath) -> JSONResponse:
        return ok(ReminderDetailOut.from_detail(await get(reminder_id)))

    @router.patch("/{reminder_id}", summary="修改提醒", response_model=ApiResponse[ReminderOut])
    async def update_one(reminder_id: ReminderIdPath, body: UpdateReminderIn) -> JSONResponse:
        return ok(ReminderOut.from_view(await update(body.to_command(reminder_id))))

    @router.delete(
        "/{reminder_id}",
        summary="删除提醒（实际是取消，保留历史）",
        response_model=ApiResponse[None],
    )
    async def delete_one(
        reminder_id: ReminderIdPath,
        reason: Annotated[
            Literal["user", "undo"],
            Query(description="undo 表示撤销一条自动识别出的提醒"),
        ] = "user",
    ) -> JSONResponse:
        await cancel(CancelReminderCommand(reminder_id=reminder_id, reason=reason))
        return ok(None)

    @router.post(
        "/{reminder_id}/complete",
        summary="完成（通知按钮带 fireId，重复调用幂等）",
        response_model=ApiResponse[ReminderOut],
    )
    async def complete_one(
        reminder_id: ReminderIdPath,
        body: Annotated[CompleteReminderIn | None, Body()] = None,
    ) -> JSONResponse:
        fire_id = None if body is None or body.fire_id is None else int(body.fire_id)
        view = await complete(CompleteReminderCommand(reminder_id=reminder_id, fire_id=fire_id))
        return ok(ReminderOut.from_view(view))

    @router.post(
        "/{reminder_id}/snooze",
        summary="推迟（通知按钮带 fireId，同一次触发只推迟一次）",
        response_model=ApiResponse[ReminderOut],
    )
    async def snooze_one(reminder_id: ReminderIdPath, body: SnoozeReminderIn) -> JSONResponse:
        return ok(ReminderOut.from_view(await snooze(body.to_command(reminder_id))))

    return router
