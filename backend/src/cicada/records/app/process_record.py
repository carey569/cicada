"""用例：加工流水线（任务 ``records.process``，详细设计 §5.3）。

**原则**：事务内不调用外部服务。每个阶段结束就提交一次检查点，重试从断点继续：

| 阶段 | 事务 | 做什么 | 检查点 |
|---|---|---|---|
| 0 认领 | tx | 已删除 / 已完成 → 结束；``start_processing`` 或 ``resume_processing`` | — |
| 1 提取 | 无 | 按类型提取正文 | — |
| 2 写正文 | tx | ``mark_extracted`` | ``extracted`` |
| 3 加工 | 无 | ``Enricher.enrich``；输出不合格 / 最后一次仍失败 → 兜底 + ``enrich_failed`` | — |
| 4 写加工结果 | tx | ``apply_enrichment``；提醒意图分组 | ``enriched`` |
| 5 建提醒 | 每个提醒一个 tx | ``ReminderScheduler.schedule``，被拒绝的降级为建议 | ``reminders_scheduled`` |
| 6 分块向量化 | 无 | 分块、分词、嵌入；嵌入失败 → ``embedding_failed`` | — |
| 7 完成 | tx | 期间被删除就丢弃；``replace_chunks``；``mark_ready``；事件 | ``indexed`` |
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ..domain.chunking import Chunk, chunk_text
from ..domain.model import (
    Checkpoint,
    CreatedReminder,
    ProcessingStatus,
    Record,
    RecordError,
    RecordId,
    RecordWarning,
    ReminderSuggestion,
)
from .config import RecordsConfig
from .enrichment import (
    EnrichmentOutcome,
    build_request,
    fallback_outcome,
    validate_enrichment,
)
from .errors import (
    PermanentProcessingError,
    ReminderRejectedError,
    TransientProcessingError,
)
from .extraction import ContentExtractor
from .ports import (
    SUBJECT_TYPE,
    Clock,
    Embedder,
    Enricher,
    ReminderScheduler,
    Tokenizer,
    UnitOfWorkFactory,
    UserContext,
)

logger = logging.getLogger(__name__)

PROCESSING_FAILED = "RECORD_PROCESSING_FAILED"
MAX_ERROR_MESSAGE = 500


@dataclass(frozen=True)
class ProcessRecordCommand:
    """加工一条记录。``attempt`` 是第几次尝试（来自任务队列），``max_attempts`` 是上限。"""

    record_id: RecordId
    attempt: int = 1
    max_attempts: int = 5


class _RecordGone(Exception):  # noqa: N818  内部控制流：记录在处理中被删除
    """记录在处理过程中被删除了。"""


def _add_reminder(reminder: CreatedReminder) -> Callable[[Record], None]:
    return lambda record: record.add_created_reminder(reminder)


def _batched[T](items: Sequence[T], size: int) -> list[Sequence[T]]:
    return [items[i : i + size] for i in range(0, len(items), max(size, 1))]


class ProcessRecord:
    """加工流水线。用例不感知自己是被谁调用的；任务类型的映射在 ``module.py``。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        extractor: ContentExtractor,
        enricher: Enricher,
        scheduler: ReminderScheduler,
        embedder: Embedder,
        tokenizer: Tokenizer,
        user: UserContext,
        clock: Clock,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._extractor = extractor
        self._enricher = enricher
        self._scheduler = scheduler
        self._embedder = embedder
        self._tokenizer = tokenizer
        self._user = user
        self._clock = clock
        self._config = config

    async def __call__(self, cmd: ProcessRecordCommand) -> None:
        """执行。临时错误且还有次数时抛 ``TransientProcessingError``（交给任务队列退避重试）。

        Raises:
            TransientProcessingError: 临时错误，还有重试次数。
            Exception: 未分类的异常（记录已退回 ``pending`` 或标为 ``failed``），交给任务队列。
        """
        started = time.monotonic()
        record = await self._claim(cmd.record_id)
        if record is None:
            return
        final = cmd.attempt >= cmd.max_attempts
        try:
            await self._run(record, cmd, final=final, started=started)
        except _RecordGone:
            logger.info("记录 %s 在处理中被删除，丢弃结果", cmd.record_id)
        except PermanentProcessingError as err:
            await self._fail(cmd.record_id, err.code, str(err), final=True, attempt=cmd.attempt)
        except TransientProcessingError as err:
            await self._fail(
                cmd.record_id, PROCESSING_FAILED, str(err), final=final, attempt=cmd.attempt
            )
            if not final:
                raise
        except Exception as err:
            # 未分类的异常按临时错误处理：先把记录状态写对，再交给任务队列
            message = f"{type(err).__name__}: {err}"
            await self._fail(
                cmd.record_id, PROCESSING_FAILED, message, final=final, attempt=cmd.attempt
            )
            raise

    async def fail_final(self, record_id: RecordId, message: str, *, attempt: int) -> None:
        """任务最终失败（超时、被回收后次数用完）时调用：记录还没完成就标为 ``failed``。"""
        await self._fail(record_id, PROCESSING_FAILED, message, final=True, attempt=attempt)

    async def _run(
        self, record: Record, cmd: ProcessRecordCommand, *, final: bool, started: float
    ) -> None:
        record_id = cmd.record_id
        if Checkpoint.EXTRACTED not in record.checkpoints:
            extraction = await self._extractor.extract(record, final_attempt=final)
            record = await self._commit(
                record_id,
                lambda r: r.mark_extracted(
                    extraction.content,
                    extraction.content_source,
                    meta_patch=extraction.meta_patch,
                    warnings=extraction.warnings,
                    max_chars=self._config.max_content_chars,
                ),
                attach=extraction.attach_file_ids,
            )
        if Checkpoint.ENRICHED not in record.checkpoints:
            outcome = await self._enrich(record, final=final)
            record = await self._commit(
                record_id,
                lambda r: r.apply_enrichment(
                    title=outcome.title,
                    summary=outcome.summary,
                    tags=outcome.tags,
                    warnings=outcome.warnings,
                    pending_reminders=outcome.plan.to_create,
                    suggestions=outcome.plan.suggestions,
                ),
            )
            if record.tags:
                await self._tokenizer.add_words(record.tags)
        if Checkpoint.REMINDERS_SCHEDULED not in record.checkpoints:
            record = await self._schedule_reminders(record)
        chunks, warnings = await self._build_chunks(record)
        await self._finish(record_id, chunks, warnings, started=started)

    # -- 事务 -----------------------------------------------------------------

    async def _claim(self, record_id: RecordId) -> Record | None:
        async with self._uow() as uow:
            record = await uow.records.find(record_id, for_update=True)
            if record is None or record.is_deleted:
                return None
            if record.status in (ProcessingStatus.READY, ProcessingStatus.FAILED):
                return None  # 重复的任务：已经处理完了
            if record.status is ProcessingStatus.PENDING:
                record.start_processing()
            else:
                record.resume_processing()  # 上次处理中崩溃，从检查点继续
            await uow.records.save(record)
            await uow.commit()
        return record

    async def _commit(
        self, record_id: RecordId, change: Callable[[Record], None], *, attach: Sequence[int] = ()
    ) -> Record:
        async with self._uow() as uow:
            record = await uow.records.find(record_id, for_update=True)
            if record is None or record.is_deleted:
                raise _RecordGone
            change(record)
            for file_id in attach:
                await uow.records.attach_file(file_id)
            await uow.records.save(record)
            await uow.commit()
        return record

    async def _fail(
        self, record_id: RecordId, code: str, message: str, *, final: bool, attempt: int
    ) -> None:
        error = RecordError(code, message[:MAX_ERROR_MESSAGE])
        async with self._uow() as uow:
            record = await uow.records.find(record_id, for_update=True)
            if record is None or record.is_deleted:
                return
            if record.status not in (ProcessingStatus.PROCESSING, ProcessingStatus.PENDING):
                return
            if final:
                record.mark_failed(error)
                await uow.events.append(
                    "records.record.failed",
                    SUBJECT_TYPE,
                    str(record_id),
                    {"code": code, "attempt": attempt},
                )
                logger.warning("记录 %s 加工失败：%s", record_id, code)
            elif record.status is ProcessingStatus.PROCESSING:
                record.mark_retryable_failure(error)
                logger.info("记录 %s 加工遇到临时错误，等待重试：%s", record_id, message[:200])
            await uow.records.save(record)
            await uow.commit()

    # -- 加工 -----------------------------------------------------------------

    async def _enrich(self, record: Record, *, final: bool) -> EnrichmentOutcome:
        assert record.id is not None  # noqa: S101  已保存的记录
        async with self._uow() as uow:
            vocabulary = [
                t.tag for t in await uow.records.tag_vocabulary(self._config.tag_vocabulary_size)
            ]
        zone = await self._user.timezone()
        now = self._clock.now()
        request = build_request(
            record,
            vocabulary=vocabulary,
            now_local=now.astimezone(zone),
            timezone=zone.key,
            config=self._config,
        )
        if request is None:
            return fallback_outcome(record, failed=False)
        try:
            enrichment = await self._enricher.enrich(request, record_id=record.id)
        except PermanentProcessingError as err:
            logger.warning("记录 %s 加工输出不合格，用兜底标题：%s", record.id, err)
            return fallback_outcome(record, failed=True)
        except TransientProcessingError:
            if not final:
                raise
            logger.warning("记录 %s 加工最后一次仍失败，用兜底标题", record.id)
            return fallback_outcome(record, failed=True)
        return validate_enrichment(
            record, enrichment, vocabulary=vocabulary, now=now, config=self._config
        )

    # -- 提醒 -----------------------------------------------------------------

    async def _schedule_reminders(self, record: Record) -> Record:
        assert record.id is not None  # noqa: S101  已保存的记录
        record_id = record.id
        known = {r.fingerprint for r in record.reminders_created}
        downgraded: list[ReminderSuggestion] = []
        for intent in record.pending_reminders:
            fingerprint = intent.fingerprint()
            if fingerprint in known:
                continue
            try:
                scheduled = await self._scheduler.schedule(intent, record_id)
            except ReminderRejectedError as err:
                downgraded.append(ReminderSuggestion.from_intent(intent, str(err)))
                continue
            created = CreatedReminder(
                reminder_id=scheduled.reminder_id,
                fingerprint=fingerprint,
                title=scheduled.title,
                fire_at=scheduled.fire_at,
                rrule=scheduled.rrule,
            )
            known.add(fingerprint)
            # 每创建一个就提交，崩溃重试时按指纹跳过，不会重复建提醒
            record = await self._commit(record_id, _add_reminder(created))
        return await self._commit(record_id, lambda r: r.record_reminders(downgraded=downgraded))

    # -- 分块、分词、向量 -------------------------------------------------------

    async def _build_chunks(self, record: Record) -> tuple[list[Chunk], list[str]]:
        assert record.id is not None  # noqa: S101  已保存的记录
        spans = chunk_text(record.indexable_text(), self._config.chunking)
        if not spans:
            return [], []
        labels = " ".join(p for p in (record.title, *record.tags, record.summary) if p)
        label_tokens = tuple(await self._tokenizer.for_index(labels)) if labels else ()
        text_tokens = [tuple(await self._tokenizer.for_index(s.text)) for s in spans]
        title = (record.title or "").strip()
        inputs = [f"{title}\n{s.text}" if title else s.text for s in spans]
        vectors: list[list[float]] | None = []
        warnings: list[str] = []
        model_id: str | None = None
        try:
            for batch in _batched(inputs, self._config.embed_batch_size):
                assert vectors is not None  # noqa: S101  循环内不会置空
                vectors += await self._embedder.embed_documents(batch, record_id=record.id)
            model_id = self._embedder.model_id
        except TransientProcessingError as err:
            logger.warning("记录 %s 向量化失败，只能按关键词检索：%s", record.id, err)
            vectors = None
            warnings.append(RecordWarning.EMBEDDING_FAILED)
        chunks = [
            Chunk(
                idx=span.idx,
                text=span.text,
                char_start=span.char_start,
                char_end=span.char_end,
                index_tokens=text_tokens[i],
                label_tokens=label_tokens if span.idx == 0 else (),
                embedding=tuple(vectors[i]) if vectors is not None else None,
                embed_model=model_id if vectors is not None else None,
            )
            for i, span in enumerate(spans)
        ]
        return chunks, warnings

    async def _finish(
        self,
        record_id: RecordId,
        chunks: Sequence[Chunk],
        warnings: Sequence[str],
        *,
        started: float,
    ) -> None:
        async with self._uow() as uow:
            record = await uow.records.find(record_id, for_update=True)
            if record is None or record.is_deleted:
                raise _RecordGone
            await uow.records.replace_chunks(record, chunks)
            record.mark_ready(self._clock.now(), warnings=warnings)
            await uow.records.save(record)
            await uow.events.append(
                "records.record.processed",
                SUBJECT_TYPE,
                str(record_id),
                {
                    "kind": record.kind.value,
                    "contentChars": len(record.content or ""),
                    "chunks": len(chunks),
                    "tags": record.tags,
                    "remindersCreated": len(record.reminders_created),
                    "reminderSuggestions": len(record.reminder_suggestions),
                    "warnings": record.warnings,
                    "durationMs": int((time.monotonic() - started) * 1000),
                    "attempts": record.process_attempts,
                },
            )
            await uow.commit()
        logger.info("记录 %s 加工完成（%s 块）", record_id, len(chunks))
