"""memory 模块的组装：路由、任务处理器、事件触发、定时重建、错误码、导出。"""

from collections.abc import Mapping
from datetime import timedelta

from pydantic_settings import BaseSettings, SettingsConfigDict

from cicada.memory.adapters.api.errors import ERROR_CODES
from cicada.memory.adapters.api.router import MemoryRoutes, build_router
from cicada.memory.adapters.cross_domain import (
    AssistantConversationAdapter,
    EvolutionLoggerAdapter,
    RecordsSourceAdapter,
    SettingsUserContext,
)
from cicada.memory.adapters.db.uow import MemoryUnitOfWork
from cicada.memory.adapters.llm import (
    ModelConsolidationJudge,
    ModelMemoryExtractor,
    ModelProfileWriter,
    RouterMemoryEmbedder,
)
from cicada.memory.app.consolidate import ConsolidateCandidate
from cicada.memory.app.export_memory import ExportMemory
from cicada.memory.app.extract import (
    ExtractFromConversation,
    ExtractFromRecord,
    HandleSourceDeleted,
)
from cicada.memory.app.manage_memories import (
    ConfirmMemory,
    CreateMemory,
    DeleteMemory,
    ListChangedMemories,
    ListMemories,
    Remember,
    RevertMemoryAction,
    SearchMemories,
    UpdateMemory,
)
from cicada.memory.app.ports import (
    EXTRACT_CONVERSATION_JOB,
    EXTRACT_RECORD_JOB,
    PROFILE_REBUILD_JOB,
    SOURCE_DELETED_JOB,
    UnitOfWork,
)
from cicada.memory.app.profile import (
    EditProfileSection,
    GetProfile,
    GetProfileVersion,
    ListProfileVersions,
    RebuildProfile,
    RollbackProfileVersion,
    UnlockProfileSection,
)
from cicada.platform.events import EventJobTrigger
from cicada.platform.jobs import JobContext, JobHandler, PermanentJobError
from cicada.platform.llm.router import ModelRouter
from cicada.platform.modules import BuildContext, DomainModule
from cicada.platform.wakeup import CronEntry

MODULE_NAME = "memory"
EXPORT_DATA_DUMP = "data_export.dump"


class MemorySettings(BaseSettings):
    """memory 配置（环境变量前缀 ``CICADA_MEMORY_``）。"""

    model_config = SettingsConfigDict(env_prefix="CICADA_MEMORY_", env_file=".env", extra="ignore")

    conversation_idle_minutes: int = 10
    """会话空闲多久后抽取记忆。"""
    profile_rebuild_cron: str = "30 23 * * *"
    """每天重建画像的时间（用户时区，默认 23:30，DeepSeek 非高峰）。"""


def _model_router(ctx: BuildContext) -> ModelRouter:
    if isinstance(ctx.llm, ModelRouter):
        return ctx.llm
    exported = ctx.exports.get("llm", "router")
    if isinstance(exported, ModelRouter):
        return exported
    raise RuntimeError("memory 需要模型网关（ctx.llm）")


def _int_payload(ctx: JobContext, key: str) -> int:
    raw = ctx.payload.get(key)
    try:
        value = int(str(raw))
    except ValueError as err:
        raise PermanentJobError(f"{ctx.type} 载荷 {key} 不合法: {dict(ctx.payload)}") from err
    if value < 1:
        raise PermanentJobError(f"{ctx.type} 载荷 {key} 必须为正整数")
    return value


def _record_processed_payload(
    _subject_type: str, subject_id: str, data: Mapping[str, object]
) -> Mapping[str, object] | None:
    if str(data.get("kind") or "") == "insight":
        return None
    return {"record_id": subject_id}


def _conversation_turn_payload(
    _subject_type: str, _subject_id: str, data: Mapping[str, object]
) -> Mapping[str, object] | None:
    cid = data.get("conversationId")
    if not cid:
        return None
    return {"conversation_id": str(cid)}


def _conversation_dedupe(
    _subject_type: str, _subject_id: str, data: Mapping[str, object]
) -> str | None:
    cid = data.get("conversationId")
    return f"conversation:{cid}" if cid else None


def build(ctx: BuildContext) -> DomainModule:
    """构建 memory 模块。"""
    cfg = MemorySettings()
    clk = ctx.clock
    router = _model_router(ctx)

    def uow() -> UnitOfWork:
        return MemoryUnitOfWork(ctx.database.session_factory)

    embedder = RouterMemoryEmbedder(router)
    extractor = ModelMemoryExtractor(router)
    judge = ModelConsolidationJudge(router)
    writer = ModelProfileWriter(router)
    user = SettingsUserContext(ctx.settings_store)
    evolutions = EvolutionLoggerAdapter(ctx.exports)

    consolidate = ConsolidateCandidate(
        uow=uow, embedder=embedder, judge=judge, evolutions=evolutions, clock=clk
    )
    extract_record = ExtractFromRecord(
        records=RecordsSourceAdapter(ctx.exports),
        extractor=extractor,
        consolidator=consolidate,
        user=user,
        clock=clk,
    )
    extract_conv = ExtractFromConversation(
        uow=uow,
        conversations=AssistantConversationAdapter(ctx.exports),
        extractor=extractor,
        consolidator=consolidate,
        user=user,
        clock=clk,
    )
    source_deleted = HandleSourceDeleted(uow=uow, clock=clk)

    list_memories = ListMemories(uow)
    create_memory = CreateMemory(uow=uow, embedder=embedder, clock=clk)
    update_memory = UpdateMemory(uow=uow, embedder=embedder, clock=clk)
    delete_memory = DeleteMemory(uow=uow, clock=clk)
    confirm_memory = ConfirmMemory(uow=uow, clock=clk)
    remember = Remember(uow=uow, embedder=embedder, clock=clk)
    search_memories = SearchMemories(uow=uow, embedder=embedder, clock=clk)
    list_changed = ListChangedMemories(uow)
    revert_memory = RevertMemoryAction(uow=uow, embedder=embedder, clock=clk)

    get_profile = GetProfile(uow=uow, clock=clk)
    list_versions = ListProfileVersions(uow)
    get_version = GetProfileVersion(uow)
    edit_section = EditProfileSection(uow=uow, clock=clk)
    unlock_section = UnlockProfileSection(uow=uow, clock=clk)
    rebuild_profile = RebuildProfile(uow=uow, writer=writer, evolutions=evolutions, clock=clk)
    rollback_profile = RollbackProfileVersion(uow=uow, clock=clk)
    export = ExportMemory(uow)

    async def run_extract_record(job: JobContext) -> None:
        await extract_record(_int_payload(job, "record_id"))

    async def run_extract_conversation(job: JobContext) -> None:
        await extract_conv(_int_payload(job, "conversation_id"))

    async def run_source_deleted(job: JobContext) -> None:
        source_type = str(job.payload.get("source_type") or "record")
        source_id = str(job.payload.get("source_id") or "")
        if not source_id:
            raise PermanentJobError("memory.on_source_deleted 缺少 source_id")
        await source_deleted(source_type, source_id)

    async def run_profile_rebuild(_job: JobContext) -> None:
        await rebuild_profile()

    routes = MemoryRoutes(
        list_memories=list_memories,
        create_memory=create_memory,
        update_memory=update_memory,
        delete_memory=delete_memory,
        confirm_memory=confirm_memory,
        get_profile=get_profile,
        list_versions=list_versions,
        get_version=get_version,
        edit_section=edit_section,
        unlock_section=unlock_section,
        rebuild_profile=rebuild_profile,
    )

    return DomainModule(
        name=MODULE_NAME,
        routers=[build_router(routes)],
        job_handlers=[
            JobHandler(
                type=EXTRACT_RECORD_JOB,
                run=run_extract_record,
                concurrency=1,
                timeout=timedelta(minutes=5),
            ),
            JobHandler(
                type=EXTRACT_CONVERSATION_JOB,
                run=run_extract_conversation,
                concurrency=1,
                timeout=timedelta(minutes=5),
            ),
            JobHandler(
                type=SOURCE_DELETED_JOB,
                run=run_source_deleted,
                concurrency=1,
                timeout=timedelta(minutes=2),
            ),
            JobHandler(
                type=PROFILE_REBUILD_JOB,
                run=run_profile_rebuild,
                concurrency=1,
                timeout=timedelta(minutes=10),
            ),
        ],
        event_triggers=[
            EventJobTrigger(
                event_type="records.record.processed",
                job_type=EXTRACT_RECORD_JOB,
                payload_builder=_record_processed_payload,
                dedupe_key_builder=lambda _st, sid, _d: f"record:{sid}",
            ),
            EventJobTrigger(
                event_type="assistant.turn.completed",
                job_type=EXTRACT_CONVERSATION_JOB,
                payload_builder=_conversation_turn_payload,
                dedupe_key_builder=_conversation_dedupe,
                delay=timedelta(minutes=cfg.conversation_idle_minutes),
                defer_on_conflict=True,
            ),
            EventJobTrigger(
                event_type="records.record.deleted",
                job_type=SOURCE_DELETED_JOB,
                payload_builder=lambda _st, sid, _d: {"source_type": "record", "source_id": sid},
                dedupe_key_builder=lambda _st, sid, _d: f"deleted:record:{sid}",
            ),
        ],
        cron_entries=[
            CronEntry(
                name=PROFILE_REBUILD_JOB,
                schedule=cfg.profile_rebuild_cron,
                job_type=PROFILE_REBUILD_JOB,
            )
        ],
        error_codes=ERROR_CODES,
        exports={
            EXPORT_DATA_DUMP: export,
            "get_profile": get_profile,
            "search_memories": search_memories,
            "remember": remember,
            "list_changed": list_changed,
            "revert_memory": revert_memory,
            "rollback_profile": rollback_profile,
        },
    )
