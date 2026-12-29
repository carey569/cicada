"""records 模块的组装：路由、任务处理器、错误码、维护步骤、导出。

依赖 reminders 导出的 ``create_reminder``、``cancel_reminders_for_record``、``list_reminders``（调用时才取，
reminders 不在时提醒降级为建议）；模型网关用 ``ctx.llm``。

任务类型：``records.process``（加工一条记录）、``records.reindex``（分批重建向量或分词）、
``records.organize_albums``（整理照片相册，每天 02:30 由 cron 入队，「现在整理」也入队它）。

导出（``ctx.exports`` 里模块名 ``records``，签名见 ``app/agent_api.py`` 和导出契约）：

- ``agent.search``：``AgentSearch``，``await (query, *, kinds, since, until, limit=8) -> list[RecordHitView]``
- ``agent.read``：``AgentRead``，``await (record_id, *, offset=0, max_chars=4000) -> RecordContentView``
- ``agent.capture_text``：``AgentCaptureText``，``await (text, *, tags=None, origin="chat") -> RecordRefView``
- ``agent.update_record``：``AgentUpdateRecord``，改标题 / 标签或追加补充内容，返回 ``RecordRefView``
- ``data_export.dump``：``ExportRecords``，``await () -> list[tuple[str, bytes]]``
- ``cli.reindex``：``RecordsReindexer``（``cicada reindex``）
- 另外导出用例实例 ``capture_text``、``search_records``、``get_record``，给以后的跨领域适配器用。
"""

import logging
from collections.abc import Awaitable, Sequence
from datetime import timedelta
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from cicada.platform.jobs import JobContext, JobHandler, PermanentJobError
from cicada.platform.llm.router import ModelRouter
from cicada.platform.maintenance import MaintenanceResult
from cicada.platform.modules import CLI_REINDEX, BuildContext, DomainModule, ModuleBuilder
from cicada.platform.security.fetch import FetchLimits, SafeFetcher
from cicada.platform.security.ssrf import SsrfPolicy
from cicada.platform.wakeup import CronEntry
from cicada.records.adapters.api.albums import AlbumsRoutes, build_albums_router
from cicada.records.adapters.api.errors import ERROR_CODES
from cicada.records.adapters.api.photo_sync import PhotoSyncRoutes, build_photo_sync_router
from cicada.records.adapters.api.router import RecordsRoutes, build_router
from cicada.records.adapters.cli import RecordsReindexer
from cicada.records.adapters.db.search_index import PgSearchIndex
from cicada.records.adapters.db.uow import RecordsUnitOfWork
from cicada.records.adapters.documents.parser import LocalDocumentParser
from cicada.records.adapters.files import StorageFileStore
from cicada.records.adapters.llm.album_planner import ModelAlbumPlanner
from cicada.records.adapters.llm.embedder import RouterEmbedder
from cicada.records.adapters.llm.enricher import ModelEnricher
from cicada.records.adapters.llm.image_reader import VisionImageReader
from cicada.records.adapters.llm.off_peak import VisionOffPeakPlanner
from cicada.records.adapters.llm.transcriber import RouterTranscriber
from cicada.records.adapters.media.ffmpeg import FfmpegTranscoder
from cicada.records.adapters.media.photos import (
    PREVIEW_SIDE,
    CachedThumbnailMaker,
    PillowPhotoInspector,
)
from cicada.records.adapters.reminders import RemindersGateway
from cicada.records.adapters.search.jieba_tokenizer import JiebaTokenizer
from cicada.records.adapters.user import SettingsUserContext
from cicada.records.adapters.web.fetcher import TrafilaturaFetcher
from cicada.records.app.accept_suggestion import AcceptReminderSuggestion
from cicada.records.app.agent_api import AgentCaptureText, AgentRead, AgentSearch, AgentUpdateRecord
from cicada.records.app.albums import (
    DissolveAlbum,
    GetAlbum,
    ListAlbums,
    OrganizeAlbums,
    RemoveAlbumPhoto,
    RenameAlbum,
    StartOrganizeAlbums,
)
from cicada.records.app.capture_insight import CaptureInsight
from cicada.records.app.capture_text import CaptureText
from cicada.records.app.config import MB, RecordsConfig
from cicada.records.app.delete_record import DeleteRecord
from cicada.records.app.errors import PermanentProcessingError
from cicada.records.app.export_records import ExportRecords
from cicada.records.app.extraction import ContentExtractor
from cicada.records.app.get_record import GetRecord
from cicada.records.app.get_record_file import GetRecordFile
from cicada.records.app.get_thumbnail import GetRecordThumbnail
from cicada.records.app.list_records import ListRecords
from cicada.records.app.photo_sync import LookupSyncedPhotos, SyncPhoto
from cicada.records.app.ports import (
    ORGANIZE_ALBUMS_JOB,
    PROCESS_JOB,
    REINDEX_JOB,
    AudioTranscoder,
    Clock,
    Embedder,
    UnitOfWork,
    WebPageFetcher,
)
from cicada.records.app.process_record import ProcessRecord, ProcessRecordCommand
from cicada.records.app.purge_deleted import PurgeDeletedRecords
from cicada.records.app.reindex import RunReindexBatch, StartReindex, parse_reindex_payload
from cicada.records.app.retry_processing import RetryProcessing
from cicada.records.app.search_records import SearchRecords
from cicada.records.app.update_record import UpdateRecordTags
from cicada.records.app.upload_file import UploadFile
from cicada.records.domain.chunking import ChunkingParams
from cicada.records.domain.errors import InvalidRecordError
from cicada.records.domain.reminder_rules import ReminderPolicy

logger = logging.getLogger(__name__)

MODULE_NAME = "records"
EXPORT_AGENT_SEARCH = "agent.search"
EXPORT_AGENT_READ = "agent.read"
EXPORT_AGENT_CAPTURE_TEXT = "agent.capture_text"
EXPORT_AGENT_UPDATE_RECORD = "agent.update_record"
EXPORT_DATA_DUMP = "data_export.dump"


class RecordsSettings(BaseSettings):
    """records 自己的配置（环境变量前缀 ``CICADA_RECORDS_``，详细设计 §11）。"""

    model_config = SettingsConfigDict(env_prefix="CICADA_RECORDS_", env_file=".env", extra="ignore")

    max_text_chars: int = 50_000
    max_file_mb: int = 50
    max_audio_seconds: int = 1200
    max_content_chars: int = 1_000_000
    pdf_ocr_max_pages: int = 20
    link_timeout_seconds: float = 15.0
    link_max_html_mb: int = 10
    link_max_redirects: int = 5
    link_allowed_ports: list[int] = [80, 443]
    duplicate_upload_window_minutes: int = 10
    reminder_auto_confidence: float = 0.8
    reminder_suggest_confidence: float = 0.5
    reminder_max_auto: int = 3
    chunk_target: int = 500
    chunk_max: int = 600
    chunk_overlap: int = 50
    embed_batch_size: int = 32
    search_candidates: int = 30
    search_rrf_k: int = 60
    search_min_similarity: float = 0.3
    search_max_results: int = 100
    process_concurrency: int = 3
    process_max_attempts: int = 5
    asr_concurrency: int = 2
    vision_concurrency: int = 3
    deleted_retention_days: int = 30
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffmpeg_timeout_seconds: float = 120.0
    jieba_user_dict: Path | None = Path("config/jieba_user_dict.txt")
    """jieba 自定义词典（不存在时忽略）。"""
    albums_cron: str = "30 2 * * *"
    """每天整理照片的时间（用户时区；默认凌晨，DeepSeek 非高峰）。"""
    albums_max_photos_per_run: int = 600
    albums_max_rounds_per_run: int = 10
    albums_batch_size: int = 150

    def to_config(self) -> RecordsConfig:
        """转换成用例用的参数。"""
        return RecordsConfig(
            max_text_chars=self.max_text_chars,
            max_file_bytes=self.max_file_mb * MB,
            max_audio_seconds=self.max_audio_seconds,
            audio_transcode_seconds=self.max_audio_seconds + 60,
            max_content_chars=self.max_content_chars,
            pdf_ocr_max_pages=self.pdf_ocr_max_pages,
            vision_concurrency=self.vision_concurrency,
            duplicate_upload_window=timedelta(minutes=self.duplicate_upload_window_minutes),
            reminder_policy=ReminderPolicy(
                auto_confidence=self.reminder_auto_confidence,
                suggest_confidence=self.reminder_suggest_confidence,
                max_auto=self.reminder_max_auto,
            ),
            chunking=ChunkingParams(
                target=self.chunk_target, max=self.chunk_max, overlap=self.chunk_overlap
            ),
            embed_batch_size=self.embed_batch_size,
            search_candidates=self.search_candidates,
            search_rrf_k=self.search_rrf_k,
            search_min_similarity=self.search_min_similarity,
            search_max_results=self.search_max_results,
            process_max_attempts=self.process_max_attempts,
            deleted_retention=timedelta(days=self.deleted_retention_days),
            albums_max_photos_per_run=self.albums_max_photos_per_run,
            albums_max_rounds_per_run=self.albums_max_rounds_per_run,
            albums_batch_size=self.albums_batch_size,
        )


def _record_id(ctx: JobContext) -> int:
    raw = ctx.payload.get("record_id")
    try:
        record_id = int(str(raw))
    except ValueError as err:
        raise PermanentJobError(f"records.process 的载荷不合法: {dict(ctx.payload)}") from err
    if record_id < 1:
        raise PermanentJobError(f"records.process 的载荷不合法: {dict(ctx.payload)}")
    return record_id


def _model_router(ctx: BuildContext) -> ModelRouter:
    if isinstance(ctx.llm, ModelRouter):
        return ctx.llm
    exported = ctx.exports.get("llm", "router")
    if isinstance(exported, ModelRouter):
        return exported
    raise RuntimeError("records 需要模型网关（ctx.llm）")


def make_builder(
    *,
    settings: RecordsSettings | None = None,
    clock: Clock | None = None,
    fetcher: WebPageFetcher | None = None,
    safe_fetcher: SafeFetcher | None = None,
    transcoder: AudioTranscoder | None = None,
    embedder: Embedder | None = None,
    tokenizer: JiebaTokenizer | None = None,
) -> ModuleBuilder:
    """返回 ``build`` 函数；测试可以替换时钟、抓取、转码、嵌入和分词。"""

    def build(ctx: BuildContext) -> DomainModule:
        cfg = settings or RecordsSettings()
        config = cfg.to_config()
        clk = clock or ctx.clock
        llm = _model_router(ctx)
        files = StorageFileStore(ctx.files)

        def uow() -> UnitOfWork:
            return RecordsUnitOfWork(ctx.database.session_factory, ctx.files)

        reminders = RemindersGateway(ctx.exports)
        user = SettingsUserContext(ctx.settings_store)
        words = tokenizer or JiebaTokenizer(user_dict=cfg.jieba_user_dict)
        vectors = embedder or RouterEmbedder(llm)
        on_shutdown = []
        if fetcher is None:
            http = safe_fetcher or SafeFetcher(
                policy=SsrfPolicy(allowed_ports=frozenset(cfg.link_allowed_ports)),
                limits=FetchLimits(
                    max_redirects=cfg.link_max_redirects,
                    total_timeout=cfg.link_timeout_seconds,
                    max_bytes=cfg.link_max_html_mb * MB,
                ),
            )
            if safe_fetcher is None:
                on_shutdown.append(http.aclose)
            web: WebPageFetcher = TrafilaturaFetcher(
                http,
                files,
                max_html_bytes=cfg.link_max_html_mb * MB,
                max_pdf_bytes=config.max_file_bytes,
            )
        else:
            web = fetcher
        extractor = ContentExtractor(
            files=files,
            transcoder=transcoder
            or FfmpegTranscoder(
                ctx.files.tmp_dir,
                ffmpeg=cfg.ffmpeg_path,
                ffprobe=cfg.ffprobe_path,
                timeout_seconds=cfg.ffmpeg_timeout_seconds,
            ),
            transcriber=RouterTranscriber(llm, concurrency=cfg.asr_concurrency),
            fetcher=web,
            images=VisionImageReader(llm),
            documents=LocalDocumentParser(),
            config=config,
        )

        async def capture_guidelines() -> Sequence[str]:
            provider = ctx.exports.get("evolution", "active_guidelines")
            if callable(provider):
                result = provider(("global", "capture"))
                if isinstance(result, Awaitable):
                    lines = await result
                    return [str(x) for x in lines]
            return ()

        process = ProcessRecord(
            uow=uow,
            extractor=extractor,
            enricher=ModelEnricher(llm, guidelines=capture_guidelines),
            scheduler=reminders,
            embedder=vectors,
            tokenizer=words,
            user=user,
            clock=clk,
            config=config,
        )
        capture = CaptureText(uow, clk, reminders, config)
        capture_insight = CaptureInsight(
            uow=uow, embedder=vectors, tokenizer=words, clock=clk, config=config
        )
        list_records_uc = ListRecords(uow, reminders)
        search = SearchRecords(
            uow=uow,
            index=PgSearchIndex(ctx.database.session_factory),
            embedder=vectors,
            tokenizer=words,
            reminders=reminders,
            config=config,
        )
        get = GetRecord(uow, reminders)
        reindex_batch = RunReindexBatch(uow, vectors, words, config)
        organize = OrganizeAlbums(
            uow=uow,
            files=files,
            inspector=PillowPhotoInspector(),
            planner=ModelAlbumPlanner(llm),
            tokenizer=words,
            user=user,
            clock=clk,
            config=config,
        )
        purge = PurgeDeletedRecords(uow, files, clk, config)

        async def run_process(job: JobContext) -> None:
            await process(
                ProcessRecordCommand(
                    record_id=_record_id(job), attempt=job.attempt, max_attempts=job.max_attempts
                )
            )

        async def process_failed(job: JobContext, error: BaseException) -> None:
            await process.fail_final(
                _record_id(job), f"{type(error).__name__}: {error}", attempt=job.attempt
            )

        async def run_reindex(job: JobContext) -> None:
            try:
                batch = parse_reindex_payload(dict(job.payload))
            except InvalidRecordError as err:
                raise PermanentJobError(str(err)) from err
            await reindex_batch(batch)

        async def run_organize(job: JobContext) -> None:
            try:
                await organize()
            except PermanentProcessingError as err:
                raise PermanentJobError(str(err)) from err

        async def purge_step() -> MaintenanceResult:
            result = await purge()
            return MaintenanceResult(
                "records.deleted", rows=result.records, detail=f"删除文件 {result.files} 个"
            )

        async def warm_up() -> None:
            try:
                async with uow() as tx:
                    vocabulary = [t.tag for t in await tx.records.tag_vocabulary(1000)]
            except Exception:  # 启动预热失败不影响服务（分词时会再初始化）
                logger.warning("读取标签词表失败，跳过预热", exc_info=True)
                vocabulary = []
            await words.warm_up(vocabulary)

        async def close_tokenizer() -> None:
            words.close()

        update_record = UpdateRecordTags(uow, words, reminders, clk, config)
        routes = RecordsRoutes(
            capture=capture,
            upload=UploadFile(uow, files, clk, reminders, config),
            list_records=list_records_uc,
            search=search,
            get=get,
            update=update_record,
            delete=DeleteRecord(uow, reminders, reminders, clk),
            retry=RetryProcessing(uow, reminders, config),
            get_file=GetRecordFile(uow, files),
            get_thumbnail=GetRecordThumbnail(uow, CachedThumbnailMaker(ctx.files)),
            get_preview=GetRecordThumbnail(uow, CachedThumbnailMaker(ctx.files, side=PREVIEW_SIDE)),
            accept_suggestion=AcceptReminderSuggestion(uow, reminders, reminders),
            max_upload_bytes=config.max_file_bytes,
        )
        albums = AlbumsRoutes(
            list_albums=ListAlbums(uow),
            get=GetAlbum(uow),
            rename=RenameAlbum(uow, words),
            remove_photo=RemoveAlbumPhoto(uow, words),
            dissolve=DissolveAlbum(uow, words),
            organize=StartOrganizeAlbums(uow),
        )
        photo_sync = PhotoSyncRoutes(
            lookup=LookupSyncedPhotos(uow),
            sync=SyncPhoto(uow, files, clk, VisionOffPeakPlanner(llm), config),
            max_upload_bytes=config.max_file_bytes,
        )
        return DomainModule(
            name=MODULE_NAME,
            routers=[
                build_router(routes),
                build_albums_router(albums),
                build_photo_sync_router(photo_sync),
            ],
            job_handlers=[
                JobHandler(
                    type=PROCESS_JOB,
                    run=run_process,
                    concurrency=cfg.process_concurrency,
                    timeout=timedelta(minutes=30),
                    on_final_failure=process_failed,
                ),
                JobHandler(
                    type=REINDEX_JOB, run=run_reindex, concurrency=1, timeout=timedelta(minutes=30)
                ),
                JobHandler(
                    type=ORGANIZE_ALBUMS_JOB,
                    run=run_organize,
                    concurrency=1,
                    timeout=timedelta(minutes=60),
                    max_attempts=3,
                ),
            ],
            cron_entries=[
                CronEntry(
                    name=ORGANIZE_ALBUMS_JOB, schedule=cfg.albums_cron, job_type=ORGANIZE_ALBUMS_JOB
                )
            ],
            error_codes=ERROR_CODES,
            maintenance_steps=[purge_step],
            exports={
                EXPORT_AGENT_SEARCH: AgentSearch(search),
                EXPORT_AGENT_READ: AgentRead(get),
                EXPORT_AGENT_CAPTURE_TEXT: AgentCaptureText(capture),
                EXPORT_AGENT_UPDATE_RECORD: AgentUpdateRecord(update_record),
                EXPORT_DATA_DUMP: ExportRecords(uow, files, user),
                CLI_REINDEX: RecordsReindexer(StartReindex(ctx.jobs)),
                "capture_text": capture,
                "capture_insight": capture_insight,
                "list_records": list_records_uc,
                "search_records": search,
                "get_record": get,
                "process_record": process,
            },
            on_startup=[warm_up] if ctx.process in ("api", "worker") else [],
            on_shutdown=[*on_shutdown, close_tokenizer],
        )

    return build


def build(ctx: BuildContext) -> DomainModule:
    """``MODULE_BUILDERS`` 用的构建函数。"""
    return make_builder()(ctx)
