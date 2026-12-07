"""用例：混合检索（``GET /records?q=``、assistant 的 ``search_records`` 工具，详细设计 §9）。

两路并发召回（向量、关键词）→ RRF 在分块上融合 → 按记录聚合 → 标签过滤 → 截取片段。
嵌入服务不可用时只走关键词一路（``degraded: ["vector"]``）；分词后没有有效词时只走向量一路。
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from ..domain.errors import InvalidRecordError
from ..domain.model import ProcessingStatus, RecordKind, normalize_tags
from ..domain.ranking import ChunkHit, fuse, order_results
from ..domain.snippet import make_snippet
from .config import RecordsConfig
from .errors import TransientProcessingError
from .ports import (
    Embedder,
    ReminderLookup,
    SearchFilter,
    SearchIndex,
    Tokenizer,
    UnitOfWorkFactory,
)
from .views import SearchHit, SearchMatch, SearchResult, to_record_views

logger = logging.getLogger(__name__)

MAX_QUERY_CHARS = 500
DEGRADED_VECTOR = "vector"


@dataclass(frozen=True)
class SearchQuery:
    """检索条件。``tags`` 要全部包含；``statuses`` 为空表示不限。"""

    q: str
    kinds: tuple[RecordKind, ...] = ()
    tags: tuple[str, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    statuses: tuple[ProcessingStatus, ...] = ()
    page: int = 1
    page_size: int = 20


class SearchRecords:
    """混合检索。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        index: SearchIndex,
        embedder: Embedder,
        tokenizer: Tokenizer,
        reminders: ReminderLookup,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._index = index
        self._embedder = embedder
        self._tokenizer = tokenizer
        self._reminders = reminders
        self._config = config

    async def _vector(self, q: str, f: SearchFilter) -> list[ChunkHit] | None:
        """向量一路；嵌入服务不可用时返回 None（降级）。"""
        try:
            vector = await self._embedder.embed_query(q)
        except TransientProcessingError as err:
            logger.warning("查询向量化失败，只按关键词检索：%s", err)
            return None
        hits = await self._index.vector_candidates(
            vector, self._embedder.model_id, f, self._config.search_candidates
        )
        return [h for h in hits if h.score >= self._config.search_min_similarity]

    async def _keyword(self, tokens: Sequence[str], f: SearchFilter) -> list[ChunkHit]:
        if not tokens:
            return []
        return await self._index.keyword_candidates(tokens, f, self._config.search_candidates)

    async def __call__(self, query: SearchQuery) -> SearchResult:
        """执行。

        Raises:
            InvalidRecordError: 搜索词为空或太长、分页参数不对、时间没带时区。
        """
        q = query.q.strip()
        if not q:
            raise InvalidRecordError("搜索词不能为空")
        if len(q) > MAX_QUERY_CHARS:
            raise InvalidRecordError(f"搜索词不能超过 {MAX_QUERY_CHARS} 字")
        if query.page < 1 or query.page_size < 1:
            raise InvalidRecordError("分页参数不正确")
        for value in (query.since, query.until):
            if value is not None and value.utcoffset() is None:
                raise InvalidRecordError("时间范围必须带时区")
        f = SearchFilter(kinds=query.kinds, since=query.since, until=query.until)
        tokens = await self._tokenizer.for_query(q)
        vector_hits, keyword_hits = await asyncio.gather(
            self._vector(q, f), self._keyword(tokens, f)
        )
        degraded = [DEGRADED_VECTOR] if vector_hits is None else []
        fused = fuse(vector_hits or [], keyword_hits, k=self._config.search_rrf_k)
        async with self._uow() as uow:
            records = await uow.records.get_many([s.record_id for s in fused])
        wanted_tags = set(normalize_tags(query.tags))
        kept = [
            s
            for s in fused
            if s.record_id in records
            and wanted_tags <= set(records[s.record_id].tags)
            and (not query.statuses or records[s.record_id].status in query.statuses)
        ]
        ordered = order_results(kept, {rid: r.captured_at for rid, r in records.items()})
        ordered = ordered[: self._config.search_max_results]
        start = (query.page - 1) * query.page_size
        page = ordered[start : start + query.page_size]
        views = await to_record_views(self._reminders, [records[s.record_id] for s in page])
        items = []
        for score, view in zip(page, views, strict=True):
            snippet = make_snippet(score.best_chunk.text, tokens)
            items.append(
                SearchHit(
                    record=view,
                    match=SearchMatch(
                        snippet=snippet.text, highlights=snippet.highlights, score=score.score
                    ),
                )
            )
        return SearchResult(
            items=items,
            total=len(ordered),
            page=query.page,
            page_size=query.page_size,
            degraded=degraded,
        )
