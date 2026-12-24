"""evolution 模块的组装：路由、任务处理器、事件触发、定时每日小结、错误码、导出。"""

from collections.abc import Mapping
from datetime import timedelta

from pydantic_settings import BaseSettings, SettingsConfigDict

from cicada.evolution.adapters.api.errors import ERROR_CODES
from cicada.evolution.adapters.api.router import EvolutionRoutes, build_router
from cicada.evolution.adapters.cross_domain import (
    AssistantConversationBridge,
    DailyDataAdapter,
    EvolutionUserSettings,
    MemoryDomainBridge,
)
from cicada.evolution.adapters.db.uow import EvolutionUnitOfWork
from cicada.evolution.adapters.llm import (
    ModelDailyReflectionWriter,
    ModelFeedbackClassifier,
    ModelGuidelineConflictChecker,
)
from cicada.evolution.app.evolutions import (
    ApproveEvolution,
    GetEvolution,
    ListEvolutions,
    LogEvolution,
    RejectEvolution,
    RollbackEvolution,
)
from cicada.evolution.app.export_evolution import ExportEvolution
from cicada.evolution.app.feedback import DetectFeedback, RecordFeedback
from cicada.evolution.app.guidelines import (
    CreateGuideline,
    ListActiveGuidelines,
    ListGuidelines,
    UpdateGuideline,
)
from cicada.evolution.app.ports import (
    DETECT_FEEDBACK_JOB,
    REFLECT_DAILY_JOB,
    UnitOfWork,
)
from cicada.evolution.app.reflections import (
    GetReflection,
    GetReflectionSettings,
    ListReflections,
    ReflectDaily,
    UpdateReflectionSettings,
)
from cicada.platform.events import EventJobTrigger
from cicada.platform.jobs import JobContext, JobHandler, PermanentJobError
from cicada.platform.llm.router import ModelRouter
from cicada.platform.modules import BuildContext, DomainModule
from cicada.platform.wakeup import CronEntry

MODULE_NAME = "evolution"
EXPORT_DATA_DUMP = "data_export.dump"


class EvolutionSettings(BaseSettings):
    """evolution 配置（环境变量前缀 ``CICADA_EVOLUTION_``）。"""

    model_config = SettingsConfigDict(
        env_prefix="CICADA_EVOLUTION_", env_file=".env", extra="ignore"
    )

    daily_reflection_cron: str = "30 22 * * *"
    """每天生成每日小结的时间（用户时区，默认 22:30）。"""


def _model_router(ctx: BuildContext) -> ModelRouter:
    if isinstance(ctx.llm, ModelRouter):
        return ctx.llm
    exported = ctx.exports.get("llm", "router")
    if isinstance(exported, ModelRouter):
        return exported
    raise RuntimeError("evolution 需要模型网关（ctx.llm）")


def _detect_feedback_payload(
    _subject_type: str, subject_id: str, data: Mapping[str, object]
) -> Mapping[str, object] | None:
    cid = data.get("conversationId")
    if not cid or not subject_id:
        return None
    return {"conversation_id": str(cid), "turn_id": subject_id}


def build(ctx: BuildContext) -> DomainModule:
    """构建 evolution 模块。"""
    cfg = EvolutionSettings()
    clk = ctx.clock
    router = _model_router(ctx)

    def uow() -> UnitOfWork:
        return EvolutionUnitOfWork(ctx.database.session_factory)

    user_settings = EvolutionUserSettings(ctx.settings_store)
    conv_bridge = AssistantConversationBridge(ctx.exports)
    mem_bridge = MemoryDomainBridge(ctx.exports)
    daily_bridge = DailyDataAdapter(ctx.exports)

    list_guidelines = ListGuidelines(uow)
    active_guidelines = ListActiveGuidelines(uow)
    create_guideline = CreateGuideline(
        uow=uow, checker=ModelGuidelineConflictChecker(router), clock=clk
    )
    update_guideline = UpdateGuideline(uow=uow, clock=clk)

    record_feedback = RecordFeedback(uow=uow, clock=clk)
    detect_feedback = DetectFeedback(
        uow=uow,
        conversations=conv_bridge,
        classifier=ModelFeedbackClassifier(router),
        memory=mem_bridge,
        create_guideline=create_guideline,
        clock=clk,
    )

    log_evolution = LogEvolution(uow=uow, clock=clk)
    list_evolutions = ListEvolutions(uow)
    get_evolution = GetEvolution(uow)
    rollback_evolution = RollbackEvolution(uow=uow, memory=mem_bridge, clock=clk)
    approve_evolution = ApproveEvolution(uow=uow, memory=mem_bridge, clock=clk)
    reject_evolution = RejectEvolution(uow=uow, clock=clk)

    reflect_daily = ReflectDaily(
        uow=uow,
        writer=ModelDailyReflectionWriter(router),
        guidelines=active_guidelines,
        data=daily_bridge,
        conversations=conv_bridge,
        memory=mem_bridge,
        settings=user_settings,
        clock=clk,
    )
    list_reflections = ListReflections(uow)
    get_reflection = GetReflection(uow)
    get_reflection_settings = GetReflectionSettings(user_settings)
    update_reflection_settings = UpdateReflectionSettings(user_settings)
    export = ExportEvolution(uow)

    async def run_detect_feedback(job: JobContext) -> None:
        try:
            cid = int(str(job.payload.get("conversation_id")))
            tid = int(str(job.payload.get("turn_id")))
        except ValueError as err:
            raise PermanentJobError(
                f"evolution.detect_feedback 载荷不合法: {dict(job.payload)}"
            ) from err
        await detect_feedback(cid, tid)

    async def run_reflect_daily(_job: JobContext) -> None:
        await reflect_daily()

    routes = EvolutionRoutes(
        record_feedback=record_feedback,
        list_guidelines=list_guidelines,
        create_guideline=create_guideline,
        update_guideline=update_guideline,
        list_evolutions=list_evolutions,
        get_evolution=get_evolution,
        rollback_evolution=rollback_evolution,
        approve_evolution=approve_evolution,
        reject_evolution=reject_evolution,
        list_reflections=list_reflections,
        get_reflection=get_reflection,
        reflect_daily=reflect_daily,
        get_reflection_settings=get_reflection_settings,
        update_reflection_settings=update_reflection_settings,
    )

    return DomainModule(
        name=MODULE_NAME,
        routers=[build_router(routes)],
        job_handlers=[
            JobHandler(
                type=DETECT_FEEDBACK_JOB,
                run=run_detect_feedback,
                concurrency=2,
                timeout=timedelta(minutes=2),
            ),
            JobHandler(
                type=REFLECT_DAILY_JOB,
                run=run_reflect_daily,
                concurrency=1,
                timeout=timedelta(minutes=5),
            ),
        ],
        event_triggers=[
            EventJobTrigger(
                event_type="assistant.turn.completed",
                job_type=DETECT_FEEDBACK_JOB,
                payload_builder=_detect_feedback_payload,
                dedupe_key_builder=lambda _st, sid, _d: f"turn:{sid}",
            )
        ],
        cron_entries=[
            CronEntry(
                name=REFLECT_DAILY_JOB,
                schedule=cfg.daily_reflection_cron,
                job_type=REFLECT_DAILY_JOB,
            )
        ],
        error_codes=ERROR_CODES,
        exports={
            EXPORT_DATA_DUMP: export,
            "active_guidelines": active_guidelines,
            "log_evolution": log_evolution,
        },
    )
