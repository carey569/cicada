"""用例：重建索引（``cicada reindex [--tokens]``，任务 ``records.reindex``，详细设计 §5.9）。

- ``embeddings``（默认）：找 ``embed_model`` 不是当前模型的分块（含 ``embedding_failed`` 留下的空向量），
  每批重新嵌入 → 批量更新 → 入队下一批；全部完成后去掉相关记录的 ``embedding_failed`` 警告。
- ``tokens``：改了分词词典后，重算全部分块的 ``search_tsv``。

换模型期间旧模型的分块暂时搜不到向量结果，关键词检索照常可用。进度写日志，不写事件。
"""

import logging
from dataclasses import dataclass
from typing import Literal

from ..domain.errors import InvalidRecordError
from ..domain.model import search_labels
from .config import RecordsConfig
from .ports import (
    REINDEX_JOB,
    ChunkEmbedding,
    ChunkForReindex,
    ChunkTokens,
    Embedder,
    JobQueue,
    Tokenizer,
    UnitOfWorkFactory,
)

logger = logging.getLogger(__name__)

type ReindexMode = Literal["embeddings", "tokens"]
REINDEX_MODES: tuple[ReindexMode, ...] = ("embeddings", "tokens")
MAX_BATCH_SIZE = 1000


@dataclass(frozen=True)
class ReindexBatch:
    """一批重建任务。"""

    mode: ReindexMode
    after_id: int = 0
    batch_size: int = 200


@dataclass(frozen=True)
class ReindexBatchResult:
    """一批的结果：处理了几块；``next_after_id`` 不为空表示还有下一批（已入队）。"""

    processed: int
    next_after_id: int | None
    warnings_cleared: int = 0


def reindex_payload(batch: ReindexBatch) -> dict[str, object]:
    """任务载荷（键用 snake_case）。"""
    return {"mode": batch.mode, "after_id": batch.after_id, "batch_size": batch.batch_size}


def parse_reindex_payload(payload: dict[str, object]) -> ReindexBatch:
    """从任务载荷还原。

    Raises:
        InvalidRecordError: 载荷不合法。
    """
    mode = payload.get("mode", "embeddings")
    after_id = payload.get("after_id", 0)
    batch_size = payload.get("batch_size", 200)
    if (
        mode not in REINDEX_MODES
        or not isinstance(after_id, int)
        or not isinstance(batch_size, int)
    ):
        raise InvalidRecordError(f"records.reindex 的载荷不合法: {payload}")
    return ReindexBatch(
        mode="tokens" if mode == "tokens" else "embeddings",
        after_id=after_id,
        batch_size=batch_size,
    )


class StartReindex:
    """入队第一批重建任务（命令行调用）。"""

    def __init__(self, jobs: JobQueue) -> None:
        self._jobs = jobs

    async def __call__(self, *, tokens_only: bool, batch_size: int) -> ReindexBatch:
        """执行。

        Raises:
            InvalidRecordError: 每批块数不在 1–1000 之间。
        """
        if not 1 <= batch_size <= MAX_BATCH_SIZE:
            raise InvalidRecordError(f"每批块数应在 1–{MAX_BATCH_SIZE} 之间")
        batch = ReindexBatch(mode="tokens" if tokens_only else "embeddings", batch_size=batch_size)
        await self._jobs.enqueue(
            REINDEX_JOB, reindex_payload(batch), dedupe_key=f"{batch.mode}:start"
        )
        return batch


def _labels(chunk: ChunkForReindex) -> str:
    return search_labels(chunk.title, chunk.tags, chunk.summary, chunk.album)


class RunReindexBatch:
    """执行一批，并在同一事务里入队下一批。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        embedder: Embedder,
        tokenizer: Tokenizer,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._embedder = embedder
        self._tokenizer = tokenizer
        self._config = config

    async def __call__(self, batch: ReindexBatch) -> ReindexBatchResult:
        """执行。

        Raises:
            TransientProcessingError: 嵌入服务不可用（任务队列会退避重试这一批）。
        """
        if batch.mode == "tokens":
            return await self._tokens(batch)
        return await self._embeddings(batch)

    async def _embeddings(self, batch: ReindexBatch) -> ReindexBatchResult:
        model_id = self._embedder.model_id
        async with self._uow() as uow:
            rows = await uow.records.chunks_needing_reindex(
                model_id, batch.after_id, batch.batch_size
            )
        if rows:
            inputs = [
                f"{r.title.strip()}\n{r.text}" if r.title and r.title.strip() else r.text
                for r in rows
            ]
            vectors: list[list[float]] = []
            for start in range(0, len(inputs), self._config.embed_batch_size):
                vectors += await self._embedder.embed_documents(
                    inputs[start : start + self._config.embed_batch_size]
                )
            updates = [
                ChunkEmbedding(row.chunk_id, tuple(vector), model_id)
                for row, vector in zip(rows, vectors, strict=True)
            ]
        else:
            updates = []
        return await self._write(batch, rows, embeddings=updates)

    async def _tokens(self, batch: ReindexBatch) -> ReindexBatchResult:
        async with self._uow() as uow:
            rows = await uow.records.chunks_after(batch.after_id, batch.batch_size)
        updates: list[ChunkTokens] = []
        for row in rows:
            labels = _labels(row) if row.idx == 0 else ""
            updates.append(
                ChunkTokens(
                    chunk_id=row.chunk_id,
                    label_tokens=tuple(await self._tokenizer.for_index(labels)) if labels else (),
                    text_tokens=tuple(await self._tokenizer.for_index(row.text)),
                )
            )
        return await self._write(batch, rows, tokens=updates)

    async def _write(
        self,
        batch: ReindexBatch,
        rows: list[ChunkForReindex],
        *,
        embeddings: list[ChunkEmbedding] | None = None,
        tokens: list[ChunkTokens] | None = None,
    ) -> ReindexBatchResult:
        more = len(rows) >= batch.batch_size
        next_after = max(r.chunk_id for r in rows) if rows and more else None
        cleared = 0
        async with self._uow() as uow:
            if embeddings:
                await uow.records.update_chunk_embeddings(embeddings)
            if tokens:
                await uow.records.update_chunk_tokens(tokens)
            if next_after is not None:
                following = ReindexBatch(batch.mode, next_after, batch.batch_size)
                await uow.jobs.enqueue(
                    REINDEX_JOB,
                    reindex_payload(following),
                    dedupe_key=f"{batch.mode}:{next_after}",
                )
            elif batch.mode == "embeddings":
                cleared = await uow.records.clear_embedding_warnings(self._embedder.model_id)
            await uow.commit()
        logger.info(
            "重建索引 %s：本批 %s 块（after_id=%s）%s",
            batch.mode,
            len(rows),
            batch.after_id,
            "，继续下一批" if next_after is not None else "，全部完成",
        )
        return ReindexBatchResult(
            processed=len(rows), next_after_id=next_after, warnings_cleared=cleared
        )
