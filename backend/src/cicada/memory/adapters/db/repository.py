"""memory 仓储实现（PostgreSQL + pgvector）。"""

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.memory.app.ports import MemoryQuery
from cicada.memory.domain.errors import MemoryNotFoundError
from cicada.memory.domain.model import (
    Memory,
    MemoryCreatedBy,
    MemoryId,
    MemoryKind,
    MemoryStatus,
    ProfileCreatedBy,
    ProfileSection,
    ProfileVersion,
    SourceRef,
)
from cicada.memory.domain.rules import SimilarMemory


def vector_literal(values: Sequence[float]) -> str:
    """浮点数列表 → pgvector 文本字面量 ``[0.1,0.2,...]``。"""
    return "[" + ",".join(f"{float(v):.8g}" for v in values) + "]"


def _parse_refs(raw: object) -> list[SourceRef]:
    if not isinstance(raw, list):
        return []
    refs: list[SourceRef] = []
    for item in raw:
        if isinstance(item, dict):
            refs.append(
                SourceRef(
                    type=str(item.get("type") or ""),
                    id=str(item.get("id") or ""),
                    quote=str(item.get("quote") or ""),
                )
            )
    return refs


def _dump_refs(refs: Sequence[SourceRef]) -> str:
    return json.dumps(
        [{"type": r.type, "id": r.id, "quote": r.quote} for r in refs], ensure_ascii=False
    )


def _row_to_memory(row: RowMapping) -> Memory:
    return Memory(
        id=int(row["id"]),
        kind=MemoryKind(str(row["kind"])),
        section=str(row["section"]),
        subject=row["subject"],
        content=str(row["content"]),
        confidence=float(row["confidence"]),
        importance=int(row["importance"]),
        status=MemoryStatus(str(row["status"])),
        pinned=bool(row["pinned"]),
        sensitive=bool(row["sensitive"]),
        source_refs=_parse_refs(row["source_refs"]),
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        superseded_by=int(row["superseded_by"]) if row["superseded_by"] is not None else None,
        access_count=int(row["access_count"]),
        last_accessed_at=row["last_accessed_at"],
        created_by=MemoryCreatedBy(str(row["created_by"])),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_profile(row: RowMapping) -> ProfileVersion:
    raw_sections = row["sections"] if isinstance(row["sections"], list) else []
    sections: list[ProfileSection] = []
    for item in raw_sections:
        if not isinstance(item, dict):
            continue
        raw_ids = item.get("memoryIds")
        mids = tuple(int(str(x)) for x in raw_ids) if isinstance(raw_ids, list) else ()
        sections.append(
            ProfileSection(
                key=str(item.get("key") or ""),
                title=str(item.get("title") or ""),
                body=str(item.get("body") or "（暂无）"),
                locked=bool(item.get("locked")),
                memory_ids=mids,
            )
        )
    return ProfileVersion(
        id=int(row["id"]),
        version=int(row["version"]),
        sections=tuple(sections),
        content_md=str(row["content_md"]),
        diff_md=row["diff_md"],
        reason=str(row["reason"]),
        created_by=ProfileCreatedBy(str(row["created_by"])),
        based_on_version=(
            int(row["based_on_version"]) if row["based_on_version"] is not None else None
        ),
        created_at=row["created_at"],
    )


_SQL_INSERT_MEMORY = text(
    "INSERT INTO memories "
    "(kind, section, subject, content, embedding, embed_model, confidence, importance, "
    "status, pinned, sensitive, source_refs, valid_from, valid_to, superseded_by, "
    "access_count, last_accessed_at, created_by, created_at, updated_at) "
    "VALUES (:kind, :section, :subject, :content, CAST(CAST(:vec AS text) AS vector), "
    ":embed_model, :confidence, :importance, :status, :pinned, :sensitive, "
    "CAST(:source_refs AS jsonb), :valid_from, :valid_to, :superseded_by, "
    ":access_count, :last_accessed_at, :created_by, "
    "COALESCE(CAST(:created_at AS timestamptz), now()), "
    "COALESCE(CAST(:updated_at AS timestamptz), now())) "
    "RETURNING id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at"
)
_SQL_GET_MEMORY = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at "
    "FROM memories WHERE id = :id"
)
_SQL_GET_MEMORY_LOCK = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at "
    "FROM memories WHERE id = :id FOR UPDATE"
)
_SQL_UPDATE_MEMORY = text(
    "UPDATE memories SET kind = :kind, section = :section, subject = :subject, "
    "content = :content, confidence = :confidence, importance = :importance, "
    "status = :status, pinned = :pinned, sensitive = :sensitive, "
    "source_refs = CAST(:source_refs AS jsonb), valid_from = :valid_from, "
    "valid_to = :valid_to, superseded_by = :superseded_by, access_count = :access_count, "
    "last_accessed_at = :last_accessed_at, "
    "updated_at = COALESCE(CAST(:updated_at AS timestamptz), now()) "
    "WHERE id = :id"
)
_SQL_UPDATE_MEMORY_WITH_VEC = text(
    "UPDATE memories SET kind = :kind, section = :section, subject = :subject, "
    "content = :content, confidence = :confidence, importance = :importance, "
    "status = :status, pinned = :pinned, sensitive = :sensitive, "
    "source_refs = CAST(:source_refs AS jsonb), valid_from = :valid_from, "
    "valid_to = :valid_to, superseded_by = :superseded_by, access_count = :access_count, "
    "last_accessed_at = :last_accessed_at, "
    "updated_at = COALESCE(CAST(:updated_at AS timestamptz), now()), "
    "embedding = CAST(CAST(:vec AS text) AS vector), embed_model = :embed_model "
    "WHERE id = :id"
)
_SQL_FIND_SIMILAR = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at, "
    "1 - (embedding <=> CAST(CAST(:vec AS text) AS vector)) AS similarity "
    "FROM memories "
    "WHERE status = ANY(CAST(:statuses AS text[])) "
    "AND (CAST(:kinds AS text[]) IS NULL OR kind = ANY(CAST(:kinds AS text[]))) "
    "AND (CAST(:exclude_sensitive AS boolean) = false OR sensitive = false) "
    "AND 1 - (embedding <=> CAST(CAST(:vec AS text) AS vector)) >= :min_sim "
    "ORDER BY CASE WHEN CAST(:subject AS text) IS NOT NULL "
    "AND subject = CAST(:subject AS text) THEN 0 ELSE 1 END, "
    "embedding <=> CAST(CAST(:vec AS text) AS vector) "
    "LIMIT :limit"
)
_SQL_COUNT_MEMORIES = text(
    "SELECT count(*) FROM memories "
    "WHERE ((CAST(:status AS text) IS NOT NULL AND status = CAST(:status AS text)) "
    "OR (CAST(:status AS text) IS NULL AND status <> 'retracted')) "
    "AND (CAST(:kind AS text) IS NULL OR kind = CAST(:kind AS text)) "
    "AND (CAST(:section AS text) IS NULL OR section = CAST(:section AS text)) "
    "AND (CAST(:q AS text) IS NULL OR content ILIKE CAST(:q AS text) "
    "OR COALESCE(subject, '') ILIKE CAST(:q AS text))"
)
_SQL_PAGE_MEMORIES = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at "
    "FROM memories "
    "WHERE ((CAST(:status AS text) IS NOT NULL AND status = CAST(:status AS text)) "
    "OR (CAST(:status AS text) IS NULL AND status <> 'retracted')) "
    "AND (CAST(:kind AS text) IS NULL OR kind = CAST(:kind AS text)) "
    "AND (CAST(:section AS text) IS NULL OR section = CAST(:section AS text)) "
    "AND (CAST(:q AS text) IS NULL OR content ILIKE CAST(:q AS text) "
    "OR COALESCE(subject, '') ILIKE CAST(:q AS text)) "
    "ORDER BY pinned DESC, importance DESC, updated_at DESC, id DESC "
    "LIMIT :limit OFFSET :offset"
)
_SQL_ACTIVE_BY_SECTION = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at "
    "FROM memories "
    "WHERE section = :section AND status = 'active' "
    "AND (CAST(:exclude_sensitive AS boolean) = false OR sensitive = false) "
    "ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT :limit"
)
_SQL_BY_SOURCE = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at "
    "FROM memories WHERE source_refs @> CAST(:needle AS jsonb) AND status <> 'retracted'"
)
_SQL_ALL_MEMORIES = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at FROM memories ORDER BY id"
)
_SQL_CHANGED_SINCE = text(
    "SELECT id, kind, section, subject, content, confidence, importance, status, pinned, "
    "sensitive, source_refs, valid_from, valid_to, superseded_by, access_count, "
    "last_accessed_at, created_by, created_at, updated_at "
    "FROM memories WHERE updated_at >= :since AND updated_at < :until AND status <> 'retracted' "
    "ORDER BY updated_at DESC LIMIT 30"
)

_SQL_PROFILE_LATEST = text(
    "SELECT id, version, sections, content_md, diff_md, reason, created_by, based_on_version, "
    "created_at FROM profile_versions ORDER BY version DESC LIMIT 1"
)
_SQL_PROFILE_BY_ID = text(
    "SELECT id, version, sections, content_md, diff_md, reason, created_by, based_on_version, "
    "created_at FROM profile_versions WHERE id = :id"
)
_SQL_PROFILE_BY_VER = text(
    "SELECT id, version, sections, content_md, diff_md, reason, created_by, based_on_version, "
    "created_at FROM profile_versions WHERE version = :ver"
)
_SQL_PROFILE_PAGE = text(
    "SELECT id, version, sections, content_md, diff_md, reason, created_by, based_on_version, "
    "created_at FROM profile_versions ORDER BY version DESC LIMIT :limit OFFSET :offset"
)
_SQL_PROFILE_ALL = text(
    "SELECT id, version, sections, content_md, diff_md, reason, created_by, based_on_version, "
    "created_at FROM profile_versions ORDER BY version ASC"
)
_SQL_PROFILE_INSERT = text(
    "INSERT INTO profile_versions "
    "(version, sections, content_md, diff_md, reason, created_by, based_on_version, created_at) "
    "VALUES (:ver, CAST(:sections AS jsonb), :content_md, :diff_md, :reason, "
    ":created_by, :based_on_version, :created_at) "
    "RETURNING id, version, sections, content_md, diff_md, reason, created_by, based_on_version, "
    "created_at"
)


class SqlMemoryRepository:
    """``memories`` 表的异步仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, memory: Memory, embedding: Sequence[float], embed_model: str) -> Memory:
        """插入记忆并返回带 ID 的实体。"""
        row = (
            (
                await self._session.execute(
                    _SQL_INSERT_MEMORY,
                    {
                        "kind": memory.kind.value,
                        "section": memory.section,
                        "subject": memory.subject,
                        "content": memory.content,
                        "vec": vector_literal(embedding),
                        "embed_model": embed_model,
                        "confidence": memory.confidence,
                        "importance": memory.importance,
                        "status": memory.status.value,
                        "pinned": memory.pinned,
                        "sensitive": memory.sensitive,
                        "source_refs": _dump_refs(memory.source_refs),
                        "valid_from": memory.valid_from,
                        "valid_to": memory.valid_to,
                        "superseded_by": memory.superseded_by,
                        "access_count": memory.access_count,
                        "last_accessed_at": memory.last_accessed_at,
                        "created_by": memory.created_by.value,
                        "created_at": memory.created_at,
                        "updated_at": memory.updated_at,
                    },
                )
            )
            .mappings()
            .one()
        )
        return _row_to_memory(row)

    async def find(self, memory_id: MemoryId, *, for_update: bool = False) -> Memory | None:
        """按 ID 查询。"""
        stmt = _SQL_GET_MEMORY_LOCK if for_update else _SQL_GET_MEMORY
        row = (await self._session.execute(stmt, {"id": memory_id})).mappings().one_or_none()
        return None if row is None else _row_to_memory(row)

    async def get(self, memory_id: MemoryId, *, for_update: bool = False) -> Memory:
        """按 ID 查询；不存在抛 ``MemoryNotFoundError``。"""
        found = await self.find(memory_id, for_update=for_update)
        if found is None:
            raise MemoryNotFoundError(memory_id)
        return found

    async def save(
        self,
        memory: Memory,
        *,
        embedding: Sequence[float] | None = None,
        embed_model: str | None = None,
    ) -> None:
        """更新记忆；可选同时更新向量。"""
        assert memory.id is not None  # noqa: S101
        params: dict[str, Any] = {
            "id": memory.id,
            "kind": memory.kind.value,
            "section": memory.section,
            "subject": memory.subject,
            "content": memory.content,
            "confidence": memory.confidence,
            "importance": memory.importance,
            "status": memory.status.value,
            "pinned": memory.pinned,
            "sensitive": memory.sensitive,
            "source_refs": _dump_refs(memory.source_refs),
            "valid_from": memory.valid_from,
            "valid_to": memory.valid_to,
            "superseded_by": memory.superseded_by,
            "access_count": memory.access_count,
            "last_accessed_at": memory.last_accessed_at,
            "updated_at": memory.updated_at,
        }
        if embedding is not None and embed_model is not None:
            params["vec"] = vector_literal(embedding)
            params["embed_model"] = embed_model
            await self._session.execute(_SQL_UPDATE_MEMORY_WITH_VEC, params)
        else:
            await self._session.execute(_SQL_UPDATE_MEMORY, params)

    async def find_similar(
        self,
        embedding: Sequence[float],
        *,
        statuses: Sequence[MemoryStatus],
        limit: int = 5,
        min_similarity: float = 0.75,
        subject: str | None = None,
        kinds: Sequence[MemoryKind] | None = None,
        exclude_sensitive: bool = False,
    ) -> list[SimilarMemory]:
        """余弦相似度召回（同 subject 优先）。"""
        params: dict[str, Any] = {
            "vec": vector_literal(embedding),
            "statuses": [s.value for s in statuses],
            "kinds": [k.value for k in kinds] if kinds else None,
            "exclude_sensitive": exclude_sensitive,
            "min_sim": min_similarity,
            "subject": subject or None,
            "limit": limit,
        }
        rows = (await self._session.execute(_SQL_FIND_SIMILAR, params)).mappings().all()
        return [SimilarMemory(_row_to_memory(r), float(r["similarity"])) for r in rows]

    async def list_page(self, query: MemoryQuery) -> tuple[list[Memory], int]:
        """分页列出记忆。"""
        q_pattern = f"%{query.q.strip()}%" if query.q and query.q.strip() else None
        params: dict[str, Any] = {
            "status": query.status.value if query.status is not None else None,
            "kind": query.kind.value if query.kind is not None else None,
            "section": query.section,
            "q": q_pattern,
            "limit": query.page_size,
            "offset": (query.page - 1) * query.page_size,
        }
        total = int((await self._session.execute(_SQL_COUNT_MEMORIES, params)).scalar_one())
        rows = (await self._session.execute(_SQL_PAGE_MEMORIES, params)).mappings().all()
        return [_row_to_memory(r) for r in rows], total

    async def list_active_by_section(
        self, section: str, *, limit: int = 40, exclude_sensitive: bool = True
    ) -> list[Memory]:
        """列出某节的 active 记忆。"""
        rows = (
            (
                await self._session.execute(
                    _SQL_ACTIVE_BY_SECTION,
                    {"section": section, "exclude_sensitive": exclude_sensitive, "limit": limit},
                )
            )
            .mappings()
            .all()
        )
        return [_row_to_memory(r) for r in rows]

    async def list_by_source(self, source_type: str, source_id: str) -> list[Memory]:
        """查询 source_refs 里包含指定来源的记忆。"""
        needle = json.dumps([{"type": source_type, "id": source_id}], ensure_ascii=False)
        rows = (await self._session.execute(_SQL_BY_SOURCE, {"needle": needle})).mappings().all()
        return [_row_to_memory(r) for r in rows]

    async def list_all(self) -> list[Memory]:
        """导出全部记忆。"""
        rows = (await self._session.execute(_SQL_ALL_MEMORIES)).mappings().all()
        return [_row_to_memory(r) for r in rows]

    async def list_changed_since(self, since: datetime, until: datetime) -> list[Memory]:
        """时间窗内新增或变更的记忆（每日小结用）。"""
        rows = (
            (await self._session.execute(_SQL_CHANGED_SINCE, {"since": since, "until": until}))
            .mappings()
            .all()
        )
        return [_row_to_memory(r) for r in rows]


class SqlMemoryCursorRepository:
    """``memory_cursors`` 仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_last_turn_id(self, conversation_id: int) -> str | None:
        """读游标。"""
        sql = text(
            "SELECT last_turn_id FROM memory_cursors "
            "WHERE source_type = 'conversation' AND source_id = :cid"
        )
        val = (await self._session.execute(sql, {"cid": conversation_id})).scalar_one_or_none()
        return None if val is None else str(val)

    async def set_last_turn_id(
        self, conversation_id: int, last_turn_id: str, now: datetime
    ) -> None:
        """写游标（upsert）。"""
        sql = text(
            "INSERT INTO memory_cursors (source_type, source_id, last_turn_id, updated_at) "
            "VALUES ('conversation', :cid, :tid, :now) "
            "ON CONFLICT (source_type, source_id) "
            "DO UPDATE SET last_turn_id = EXCLUDED.last_turn_id, updated_at = EXCLUDED.updated_at"
        )
        await self._session.execute(sql, {"cid": conversation_id, "tid": last_turn_id, "now": now})


class SqlProfileRepository:
    """``profile_versions`` 仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def latest(self) -> ProfileVersion | None:
        """最新版画像。"""
        row = (await self._session.execute(_SQL_PROFILE_LATEST)).mappings().one_or_none()
        return None if row is None else _row_to_profile(row)

    async def get_by_id(self, version_id: int) -> ProfileVersion | None:
        """按主键 ID 查。"""
        row = (
            (await self._session.execute(_SQL_PROFILE_BY_ID, {"id": version_id}))
            .mappings()
            .one_or_none()
        )
        return None if row is None else _row_to_profile(row)

    async def get_by_version(self, version: int) -> ProfileVersion | None:
        """按版本号查。"""
        row = (
            (await self._session.execute(_SQL_PROFILE_BY_VER, {"ver": version}))
            .mappings()
            .one_or_none()
        )
        return None if row is None else _row_to_profile(row)

    async def list_versions(
        self, *, page: int = 1, page_size: int = 20
    ) -> tuple[list[ProfileVersion], int]:
        """分页列出历史版本（倒序）。"""
        total = int(
            (
                await self._session.execute(text("SELECT count(*) FROM profile_versions"))
            ).scalar_one()
        )
        rows = (
            (
                await self._session.execute(
                    _SQL_PROFILE_PAGE,
                    {"limit": page_size, "offset": (page - 1) * page_size},
                )
            )
            .mappings()
            .all()
        )
        return [_row_to_profile(r) for r in rows], total

    async def list_all(self) -> list[ProfileVersion]:
        """导出全部版本（升序）。"""
        rows = (await self._session.execute(_SQL_PROFILE_ALL)).mappings().all()
        return [_row_to_profile(r) for r in rows]

    async def add_version(
        self,
        *,
        sections: Sequence[ProfileSection],
        content_md: str,
        diff_md: str | None,
        reason: str,
        created_by: ProfileCreatedBy,
        based_on_version: int | None,
        now: datetime,
    ) -> ProfileVersion:
        """写入新版本画像（串行锁表防版本号冲突）。"""
        await self._session.execute(text("LOCK TABLE profile_versions IN EXCLUSIVE MODE"))
        next_ver = int(
            (
                await self._session.execute(
                    text("SELECT COALESCE(MAX(version), 0) + 1 FROM profile_versions")
                )
            ).scalar_one()
        )
        sections_json = json.dumps(
            [
                {
                    "key": s.key,
                    "title": s.title,
                    "body": s.body,
                    "locked": s.locked,
                    "memoryIds": [str(mid) for mid in s.memory_ids],
                }
                for s in sections
            ],
            ensure_ascii=False,
        )
        row = (
            (
                await self._session.execute(
                    _SQL_PROFILE_INSERT,
                    {
                        "ver": next_ver,
                        "sections": sections_json,
                        "content_md": content_md,
                        "diff_md": diff_md,
                        "reason": reason,
                        "created_by": created_by.value,
                        "based_on_version": based_on_version,
                        "created_at": now,
                    },
                )
            )
            .mappings()
            .one()
        )
        return _row_to_profile(row)
