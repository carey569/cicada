"""evolution HTTP 路由（自进化详细设计 §6）：``/feedback``、``/guidelines``、``/evolutions``、``/reflections``。"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query, status
from fastapi.responses import JSONResponse

from cicada.evolution.app.evolutions import (
    ApproveEvolution,
    GetEvolution,
    ListEvolutions,
    RejectEvolution,
    RollbackEvolution,
)
from cicada.evolution.app.feedback import RecordFeedback, RecordFeedbackCommand
from cicada.evolution.app.guidelines import (
    CreateGuideline,
    CreateGuidelineCommand,
    ListGuidelines,
    UpdateGuideline,
    UpdateGuidelineCommand,
)
from cicada.evolution.app.reflections import (
    GetReflection,
    GetReflectionSettings,
    ListReflections,
    ReflectDaily,
    UpdateReflectionSettings,
)
from cicada.evolution.domain.model import (
    EvolutionImportance,
    EvolutionMechanism,
    EvolutionStatus,
    FeedbackTargetType,
    GuidelineScope,
    GuidelineSource,
    GuidelineStatus,
    ReflectionPeriod,
)
from cicada.platform.api import ApiResponse, Page, PageParams, ok, page_params

from .schemas import (
    CreateFeedbackIn,
    CreateFeedbackOut,
    CreateGuidelineIn,
    EvolutionImportanceLiteral,
    EvolutionMechanismLiteral,
    EvolutionOut,
    EvolutionStatusLiteral,
    GuidelineOut,
    GuidelineStatusLiteral,
    ReflectionOut,
    ReflectionPeriodLiteral,
    ReflectionSettingsOut,
    RollbackEvolutionOut,
    UpdateGuidelineIn,
    UpdateReflectionSettingsIn,
)

_MAX_ID = 2**63 - 1
type IdPath = Annotated[int, Path(ge=1, le=_MAX_ID)]


@dataclass(frozen=True)
class EvolutionRoutes:
    """路由依赖集合。"""

    record_feedback: RecordFeedback
    list_guidelines: ListGuidelines
    create_guideline: CreateGuideline
    update_guideline: UpdateGuideline
    list_evolutions: ListEvolutions
    get_evolution: GetEvolution
    rollback_evolution: RollbackEvolution
    approve_evolution: ApproveEvolution
    reject_evolution: RejectEvolution
    list_reflections: ListReflections
    get_reflection: GetReflection
    reflect_daily: ReflectDaily
    get_reflection_settings: GetReflectionSettings
    update_reflection_settings: UpdateReflectionSettings


def build_router(deps: EvolutionRoutes) -> APIRouter:
    """构建 evolution 路由。"""
    router = APIRouter(tags=["evolution"])

    # -- 反馈 -----------------------------------------------------------------

    @router.post(
        "/feedback",
        summary="提交显式反馈（👍 / 👎）",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[CreateFeedbackOut],
    )
    async def create_feedback(body: Annotated[CreateFeedbackIn, Body()]) -> JSONResponse:
        saved = await deps.record_feedback(
            RecordFeedbackCommand(
                target_type=FeedbackTargetType(body.target_type),
                target_id=body.target_id,
                value=body.value,
                comment=body.comment,
            )
        )
        return ok(
            CreateFeedbackOut(feedback_id=str(saved.id or 0)),
            status_code=status.HTTP_201_CREATED,
        )

    # -- 准则 -----------------------------------------------------------------

    @router.get(
        "/guidelines",
        summary="列出行为准则",
        response_model=ApiResponse[list[GuidelineOut]],
    )
    async def list_guidelines(
        status_filter: Annotated[
            GuidelineStatusLiteral | None, Query(alias="status", description="按状态筛选")
        ] = None,
    ) -> JSONResponse:
        items = await deps.list_guidelines(
            GuidelineStatus(status_filter) if status_filter is not None else None
        )
        return ok([GuidelineOut.from_domain(g) for g in items])

    @router.post(
        "/guidelines",
        summary="手动新建一条行为准则",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[GuidelineOut | None],
    )
    async def create_guideline(body: Annotated[CreateGuidelineIn, Body()]) -> JSONResponse:
        created = await deps.create_guideline(
            CreateGuidelineCommand(
                scope=GuidelineScope(body.scope),
                content=body.content,
                source=GuidelineSource.MANUAL,
                active=True,
                reason="用户手动添加准则",
            )
        )
        if created is None:
            return ok(None, status_code=status.HTTP_200_OK)
        return ok(GuidelineOut.from_domain(created), status_code=status.HTTP_201_CREATED)

    @router.patch(
        "/guidelines/{guideline_id}",
        summary="编辑准则或切换启用/停用状态",
        response_model=ApiResponse[GuidelineOut],
    )
    async def update_guideline(
        guideline_id: IdPath, body: Annotated[UpdateGuidelineIn, Body()]
    ) -> JSONResponse:
        updated = await deps.update_guideline(
            UpdateGuidelineCommand(
                guideline_id=guideline_id,
                content=body.content,
                scope=GuidelineScope(body.scope) if body.scope is not None else None,
                status=GuidelineStatus(body.status) if body.status is not None else None,
            )
        )
        return ok(GuidelineOut.from_domain(updated))

    # -- 进化日志 --------------------------------------------------------------

    @router.get(
        "/evolutions",
        summary="分页查询进化日志与待确认提议",
        response_model=ApiResponse[Page[EvolutionOut]],
    )
    async def list_evolutions(
        params: Annotated[PageParams, Depends(page_params)],
        mechanism: Annotated[EvolutionMechanismLiteral | None, Query()] = None,
        importance: Annotated[EvolutionImportanceLiteral | None, Query()] = None,
        status_filter: Annotated[EvolutionStatusLiteral | None, Query(alias="status")] = None,
    ) -> JSONResponse:
        page = await deps.list_evolutions(
            mechanism=EvolutionMechanism(mechanism) if mechanism is not None else None,
            importance=EvolutionImportance(importance) if importance is not None else None,
            status=EvolutionStatus(status_filter) if status_filter is not None else None,
            page=params.page,
            page_size=params.page_size,
        )
        return ok(
            Page[EvolutionOut](
                items=[EvolutionOut.from_domain(e) for e in page.items],
                total=page.total,
                page=page.page,
                page_size=page.page_size,
            )
        )

    @router.get(
        "/evolutions/{evolution_id}",
        summary="获取进化日志详情",
        response_model=ApiResponse[EvolutionOut],
    )
    async def get_evolution(evolution_id: IdPath) -> JSONResponse:
        return ok(EvolutionOut.from_domain(await deps.get_evolution(evolution_id)))

    @router.post(
        "/evolutions/{evolution_id}/rollback",
        summary="一键回滚一条已生效的变更",
        response_model=ApiResponse[RollbackEvolutionOut],
    )
    async def rollback_evolution(evolution_id: IdPath) -> JSONResponse:
        reverse = await deps.rollback_evolution(evolution_id)
        return ok(RollbackEvolutionOut(rollback_evolution_id=str(reverse.id or 0)))

    @router.post(
        "/evolutions/{evolution_id}/approve",
        summary="批准一条待确认提议",
        response_model=ApiResponse[EvolutionOut],
    )
    async def approve_evolution(evolution_id: IdPath) -> JSONResponse:
        return ok(EvolutionOut.from_domain(await deps.approve_evolution(evolution_id)))

    @router.post(
        "/evolutions/{evolution_id}/reject",
        summary="拒绝一条待确认提议（30 天内不再重复提出）",
        response_model=ApiResponse[EvolutionOut],
    )
    async def reject_evolution(evolution_id: IdPath) -> JSONResponse:
        return ok(EvolutionOut.from_domain(await deps.reject_evolution(evolution_id)))

    # -- 定期回顾 --------------------------------------------------------------

    @router.get(
        "/reflections",
        summary="分页列出每日小结 / 回顾",
        response_model=ApiResponse[Page[ReflectionOut]],
    )
    async def list_reflections(
        params: Annotated[PageParams, Depends(page_params)],
        period: Annotated[ReflectionPeriodLiteral | None, Query()] = None,
    ) -> JSONResponse:
        page = await deps.list_reflections(
            period=ReflectionPeriod(period) if period is not None else None,
            page=params.page,
            page_size=params.page_size,
        )
        return ok(
            Page[ReflectionOut](
                items=[ReflectionOut.from_domain(r) for r in page.items],
                total=page.total,
                page=page.page,
                page_size=page.page_size,
            )
        )

    @router.get(
        "/reflections/settings",
        summary="读取每日小结推送开关",
        response_model=ApiResponse[ReflectionSettingsOut],
    )
    async def get_reflection_settings() -> JSONResponse:
        cfg = await deps.get_reflection_settings()
        return ok(ReflectionSettingsOut(daily_notify=cfg.daily_notify))

    @router.patch(
        "/reflections/settings",
        summary="设置每日小结推送开关",
        response_model=ApiResponse[ReflectionSettingsOut],
    )
    async def update_reflection_settings(
        body: Annotated[UpdateReflectionSettingsIn, Body()],
    ) -> JSONResponse:
        cfg = await deps.update_reflection_settings(daily_notify=body.daily_notify)
        return ok(ReflectionSettingsOut(daily_notify=cfg.daily_notify))

    @router.post(
        "/reflections/daily",
        summary="立即生成今天的每日小结",
        response_model=ApiResponse[ReflectionOut | None],
    )
    async def generate_daily_now() -> JSONResponse:
        created = await deps.reflect_daily()
        return ok(ReflectionOut.from_domain(created) if created is not None else None)

    @router.get(
        "/reflections/{reflection_id}",
        summary="查看某篇回顾详情",
        response_model=ApiResponse[ReflectionOut],
    )
    async def get_reflection(reflection_id: IdPath) -> JSONResponse:
        return ok(ReflectionOut.from_domain(await deps.get_reflection(reflection_id)))

    return router
