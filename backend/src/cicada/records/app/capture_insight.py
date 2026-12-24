"""用例：写入一条 ``insight`` 记录（每日小结、周回顾等，不触发记忆抽取）。"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from ..domain.chunking import Chunk, chunk_text
from ..domain.model import Record, RecordId, RecordWarning
from .config import RecordsConfig
from .errors import TransientProcessingError
from .ports import Clock, Embedder, Tokenizer, UnitOfWorkFactory

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CaptureInsightCommand:
    """发布一条反思记录。"""

    title: str
    body_md: str
    tags: Sequence[str] = ("回顾",)
    captured_at: datetime | None = None


class CaptureInsight:
    """直接保存为 ready 的 ``insight`` 记录并建检索索引（不发 ``records.record.processed``，防回流）。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        embedder: Embedder,
        tokenizer: Tokenizer,
        clock: Clock,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._embedder = embedder
        self._tokenizer = tokenizer
        self._clock = clock
        self._config = config

    async def __call__(self, cmd: CaptureInsightCommand) -> RecordId:
        """写入并索引，返回新记录 ID。"""
        now = cmd.captured_at or self._clock.now()
        record = Record.capture_insight(cmd.title, cmd.body_md, captured_at=now, tags=cmd.tags)
        async with self._uow() as uow:
            added = await uow.records.add(record)
            await uow.commit()
        assert added.id is not None  # noqa: S101
        spans = chunk_text(added.indexable_text(), self._config.chunking)
        if not spans:
            return added.id
        labels = added.search_labels()
        label_tokens = tuple(await self._tokenizer.for_index(labels)) if labels else ()
        text_tokens = [tuple(await self._tokenizer.for_index(s.text)) for s in spans]
        title = (added.title or "").strip()
        inputs = [f"{title}\n{s.text}" if title else s.text for s in spans]
        vectors: list[list[float]] | None = None
        model_id: str | None = None
        try:
            vectors = await self._embedder.embed_documents(inputs, record_id=added.id)
            model_id = self._embedder.model_id
        except TransientProcessingError:
            logger.warning("insight 记录 %s 向量化失败，降级为仅关键词检索", added.id)
            added.warnings.append(RecordWarning.EMBEDDING_FAILED)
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
        async with self._uow() as uow:
            await uow.records.replace_chunks(added, chunks)
            if added.warnings:
                await uow.records.save(added)
            await uow.commit()
        return added.id
