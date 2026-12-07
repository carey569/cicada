"""``SearchIndex`` 的实现：两路召回的 SQL（详细设计 §9.2）。

每路在一个只读短事务里执行；向量一路用 ``SET LOCAL`` 打开 pgvector 0.8 的迭代扫描，
带过滤条件时继续扫描，不会因为过滤掉一部分而结果不足。
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.records.app.ports import SearchFilter
from cicada.records.domain.ranking import ChunkHit

from .repository import vector_literal

EF_SEARCH = 100


def _filters(f: SearchFilter, params: dict[str, Any]) -> str:
    """kind / 时间范围的 SQL 条件（只拼接固定的片段，值全部参数化）。"""
    conditions: list[str] = []
    if f.kinds:
        conditions.append("c.kind = ANY(:kinds)")
        params["kinds"] = [k.value for k in f.kinds]
    if f.since is not None:
        conditions.append("c.captured_at >= :since")
        params["since"] = f.since
    if f.until is not None:
        conditions.append("c.captured_at < :until")
        params["until"] = f.until
    return "".join(f" AND {c}" for c in conditions)


def keyword_query_text(tokens: Sequence[str]) -> str:
    """查询分词 → ``websearch_to_tsquery`` 的输入：每个词去掉双引号后加双引号，用 OR 连接。"""
    quoted = []
    for token in tokens:
        cleaned = token.replace('"', " ").strip()
        if cleaned:
            quoted.append(f'"{cleaned}"')
    return " OR ".join(dict.fromkeys(quoted))


class PgSearchIndex:
    """pgvector + tsvector 两路召回。"""

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, ef_search: int = EF_SEARCH
    ) -> None:
        self._session_factory = session_factory
        self._ef_search = int(ef_search)

    async def vector_candidates(
        self, vector: Sequence[float], embed_model: str, f: SearchFilter, limit: int
    ) -> list[ChunkHit]:
        """按余弦距离召回，``score`` 是相似度（1 - 距离）。"""
        params: dict[str, Any] = {
            "vec": vector_literal(vector),
            "model": embed_model,
            "limit": limit,
        }
        conditions = _filters(f, params)
        sql = text(
            "SELECT c.id, c.record_id, c.idx, c.text, "
            "1 - (c.embedding <=> CAST(CAST(:vec AS text) AS vector)) AS similarity "
            "FROM chunks c WHERE c.embed_model = :model AND c.embedding IS NOT NULL"
            + conditions
            + " ORDER BY c.embedding <=> CAST(CAST(:vec AS text) AS vector) LIMIT :limit"
        )
        async with self._session_factory() as session, session.begin():
            # SET LOCAL 只在当前事务内生效；ef_search 是整数，不能参数化
            await session.execute(text(f"SET LOCAL hnsw.ef_search = {self._ef_search}"))
            await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
            rows = (await session.execute(sql, params)).all()
        hits = [
            ChunkHit(int(r.id), int(r.record_id), int(r.idx), str(r.text), float(r.similarity))
            for r in rows
        ]
        # relaxed_order 下结果可能略微乱序，按相似度重新排一次
        return sorted(hits, key=lambda h: h.score, reverse=True)

    async def keyword_candidates(
        self, tokens: Sequence[str], f: SearchFilter, limit: int
    ) -> list[ChunkHit]:
        """按 ``ts_rank_cd`` 召回（第 0 块的标题标签是 A 权重）。"""
        query_text = keyword_query_text(tokens)
        if not query_text:
            return []
        params: dict[str, Any] = {"query": query_text, "limit": limit}
        conditions = _filters(f, params)
        sql = text(
            "SELECT c.id, c.record_id, c.idx, c.text, ts_rank_cd(c.search_tsv, q) AS rank "
            "FROM chunks c, websearch_to_tsquery('simple', :query) q "
            "WHERE c.search_tsv @@ q" + conditions + " ORDER BY rank DESC, c.id DESC LIMIT :limit"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).all()
        return [
            ChunkHit(int(r.id), int(r.record_id), int(r.idx), str(r.text), float(r.rank))
            for r in rows
        ]
