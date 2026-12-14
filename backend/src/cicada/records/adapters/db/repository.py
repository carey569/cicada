"""``RecordRepository`` 的 SQLAlchemy 实现：ORM 行 ↔ 领域对象的转换只在这里。

``meta`` jsonb 里除了类型相关的信息（``asr``、``web``、``pages``、``image``、``duplicate_of``）外，
还存放领域对象上的结构化字段：``pipeline``（检查点）、``file``、``reminders_created``、
``reminder_suggestions``、``pending_reminders``。
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Select, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.platform.files import FileStorage, StoredFileNotFoundError
from cicada.platform.jsonvalue import JsonValue
from cicada.records.app.errors import DuplicateIdempotencyKeyError
from cicada.records.app.ports import (
    ChunkEmbedding,
    ChunkForReindex,
    ChunkTokens,
    RecordListQuery,
    RecordPage,
    TagCount,
)
from cicada.records.domain.chunking import Chunk
from cicada.records.domain.errors import RecordFileMissingError, RecordNotFoundError
from cicada.records.domain.model import (
    AlbumRef,
    Checkpoint,
    ContentSource,
    CreatedReminder,
    FileInfo,
    ProcessingStatus,
    Record,
    RecordError,
    RecordKind,
    RecordOrigin,
    ReminderIntent,
    ReminderSuggestion,
)

from .models import RecordRow

_STRUCTURED_META_KEYS = (
    "pipeline",
    "file",
    "reminders_created",
    "reminder_suggestions",
    "pending_reminders",
)


def vector_literal(values: Sequence[float] | None) -> str | None:
    """向量 → pgvector 的文本表示 ``[0.1,0.2,...]``（SQL 里 ``CAST(CAST(:v AS text) AS vector)``）。"""
    if values is None:
        return None
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


def _dt(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"不是时间字符串: {value!r}")
    return datetime.fromisoformat(value)


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _intent_to_json(intent: ReminderIntent) -> dict[str, JsonValue]:
    return {
        "title": intent.title,
        "fire_at": intent.fire_at.isoformat(),
        "rrule": intent.rrule,
        "note": intent.note,
        "confidence": intent.confidence,
        "evidence": intent.evidence,
        "advance": list(intent.advance),
    }


def _advance(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(v for v in value if isinstance(v, str))


def _intent_from_json(data: Mapping[str, Any]) -> ReminderIntent:
    return ReminderIntent(
        title=str(data.get("title", "")),
        fire_at=_dt(data.get("fire_at")),
        rrule=_str_or_none(data.get("rrule")),
        note=str(data.get("note", "")),
        confidence=float(data.get("confidence", 0.0)),
        evidence=str(data.get("evidence", "")),
        advance=_advance(data.get("advance")),
    )


def _created_to_json(reminder: CreatedReminder) -> dict[str, JsonValue]:
    return {
        "reminder_id": reminder.reminder_id,
        "fingerprint": reminder.fingerprint,
        "title": reminder.title,
        "fire_at": reminder.fire_at.isoformat(),
        "rrule": reminder.rrule,
        "auto": reminder.auto,
    }


def _created_from_json(data: Mapping[str, Any]) -> CreatedReminder:
    return CreatedReminder(
        reminder_id=int(data["reminder_id"]),
        fingerprint=str(data["fingerprint"]),
        title=str(data.get("title", "")),
        fire_at=_dt(data.get("fire_at")),
        rrule=_str_or_none(data.get("rrule")),
        auto=bool(data.get("auto", True)),
    )


def _suggestion_to_json(suggestion: ReminderSuggestion) -> dict[str, JsonValue]:
    return {
        "fingerprint": suggestion.fingerprint,
        "title": suggestion.title,
        "fire_at": suggestion.fire_at.isoformat(),
        "rrule": suggestion.rrule,
        "note": suggestion.note,
        "confidence": suggestion.confidence,
        "evidence": suggestion.evidence,
        "reason": suggestion.reason,
        "accepted_reminder_id": suggestion.accepted_reminder_id,
        "advance": list(suggestion.advance),
    }


def _suggestion_from_json(data: Mapping[str, Any]) -> ReminderSuggestion:
    accepted = data.get("accepted_reminder_id")
    return ReminderSuggestion(
        fingerprint=str(data["fingerprint"]),
        title=str(data.get("title", "")),
        fire_at=_dt(data.get("fire_at")),
        rrule=_str_or_none(data.get("rrule")),
        note=str(data.get("note", "")),
        confidence=float(data.get("confidence", 0.0)),
        evidence=str(data.get("evidence", "")),
        reason=_str_or_none(data.get("reason")),
        accepted_reminder_id=int(accepted) if accepted is not None else None,
        advance=_advance(data.get("advance")),
    )


def _meta_out(record: Record) -> dict[str, JsonValue]:
    meta: dict[str, Any] = dict(record.meta)
    meta["pipeline"] = sorted(c.value for c in record.checkpoints)
    if record.file is not None:
        meta["file"] = {
            "name": record.file.name,
            "mime": record.file.mime,
            "size": record.file.size,
        }
    meta["reminders_created"] = [_created_to_json(r) for r in record.reminders_created]
    meta["reminder_suggestions"] = [_suggestion_to_json(s) for s in record.reminder_suggestions]
    meta["pending_reminders"] = [_intent_to_json(i) for i in record.pending_reminders]
    return meta


def _list_of_dicts(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def to_record(row: RecordRow) -> Record:
    """ORM 行 → 领域对象。"""
    meta: dict[str, Any] = dict(row.meta) if isinstance(row.meta, dict) else {}
    structured = {key: meta.pop(key, None) for key in _STRUCTURED_META_KEYS}
    file_meta = structured["file"]
    error = row.error if isinstance(row.error, dict) else None
    return Record(
        id=row.id,
        kind=RecordKind(row.kind),
        origin=RecordOrigin(row.origin),
        raw_text=row.raw_text,
        source_url=row.source_url,
        file_id=row.file_id,
        captured_at=row.captured_at,
        taken_at=row.taken_at,
        file=FileInfo(
            name=_str_or_none(file_meta.get("name")),
            mime=str(file_meta.get("mime", "application/octet-stream")),
            size=int(file_meta.get("size", 0)),
        )
        if isinstance(file_meta, dict)
        else None,
        status=ProcessingStatus(row.status),
        content=row.content,
        content_source=ContentSource(row.content_source) if row.content_source else None,
        title=row.title,
        summary=row.summary,
        tags=list(row.tags or []),
        title_by_user=row.title_by_user,
        tags_by_user=row.tags_by_user,
        error=RecordError(str(error.get("code", "")), str(error.get("message", "")))
        if error is not None
        else None,
        warnings=list(row.warnings or []),
        checkpoints={
            Checkpoint(c)
            for c in (structured["pipeline"] or [])
            if c in Checkpoint.__members__.values()
        },
        process_attempts=row.process_attempts,
        meta=meta,
        reminders_created=[
            _created_from_json(d) for d in _list_of_dicts(structured["reminders_created"])
        ],
        reminder_suggestions=[
            _suggestion_from_json(d) for d in _list_of_dicts(structured["reminder_suggestions"])
        ],
        pending_reminders=[
            _intent_from_json(d) for d in _list_of_dicts(structured["pending_reminders"])
        ],
        idempotency_key=row.idempotency_key,
        created_at=row.created_at,
        updated_at=row.updated_at,
        processed_at=row.processed_at,
        deleted_at=row.deleted_at,
    )


def _mutable_values(record: Record) -> dict[str, Any]:
    return {
        "status": record.status.value,
        "content": record.content,
        "content_source": record.content_source.value if record.content_source else None,
        "title": record.title,
        "summary": record.summary,
        "tags": list(record.tags),
        "title_by_user": record.title_by_user,
        "tags_by_user": record.tags_by_user,
        "error": None
        if record.error is None
        else {"code": record.error.code, "message": record.error.message},
        "warnings": list(record.warnings),
        "process_attempts": record.process_attempts,
        "meta": _meta_out(record),
        "processed_at": record.processed_at,
        "deleted_at": record.deleted_at,
        "taken_at": record.taken_at,
    }


_INSERT_CHUNK = text(
    "INSERT INTO chunks (record_id, idx, text, char_start, char_end, kind, captured_at, "
    "embedding, embed_model, search_tsv) VALUES (:record_id, :idx, :text, :char_start, :char_end, "
    ":kind, :captured_at, CAST(CAST(:embedding AS text) AS vector), :embed_model, "
    "setweight(to_tsvector('simple', :label_tokens), 'A') || "
    "setweight(to_tsvector('simple', :text_tokens), 'D'))"
)
_REINDEX_COLUMNS = (
    "SELECT c.id, c.record_id, c.idx, c.text, r.title, r.tags, r.summary, "
    "r.meta -> 'album' AS album "
    "FROM chunks c JOIN records r ON r.id = c.record_id "
)


def _tokens(tokens: Sequence[str]) -> str:
    return " ".join(tokens)


class SqlRecordRepository:
    """``records``、``chunks`` 两张表；绑定在 UoW 的 session 上。"""

    def __init__(self, session: AsyncSession, files: FileStorage) -> None:
        self._session = session
        self._files = files

    async def add(self, record: Record) -> Record:
        """插入并返回带 ID 的记录。"""
        row = RecordRow(
            kind=record.kind.value,
            origin=record.origin.value,
            raw_text=record.raw_text,
            source_url=record.source_url,
            file_id=record.file_id,
            idempotency_key=record.idempotency_key,
            captured_at=record.captured_at,
            **_mutable_values(record),
        )
        self._session.add(row)
        try:
            await self._session.flush()
        except IntegrityError as err:
            if "records_idempotency_key_key" in str(err.orig):
                raise DuplicateIdempotencyKeyError from err
            raise
        await self._session.refresh(row)
        return to_record(row)

    async def _row(self, record_id: int, *, for_update: bool) -> RecordRow | None:
        stmt = select(RecordRow).where(RecordRow.id == record_id)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self._session.execute(stmt.execution_options(populate_existing=True))
        return result.scalar_one_or_none()

    async def get(self, record_id: int, *, for_update: bool = False) -> Record:
        """按 ID 取未删除的记录。"""
        row = await self._row(record_id, for_update=for_update)
        if row is None or row.deleted_at is not None:
            raise RecordNotFoundError(record_id)
        return to_record(row)

    async def find(self, record_id: int, *, for_update: bool = False) -> Record | None:
        """按 ID 取（含已删除的）。"""
        row = await self._row(record_id, for_update=for_update)
        return None if row is None else to_record(row)

    async def find_by_idempotency_key(self, key: str) -> Record | None:
        """按幂等键找。"""
        row = (
            await self._session.execute(select(RecordRow).where(RecordRow.idempotency_key == key))
        ).scalar_one_or_none()
        return None if row is None else to_record(row)

    async def find_latest_by_file(self, file_id: int) -> Record | None:
        """引用这个文件、未删除的最新一条记录。"""
        row = (
            await self._session.execute(
                select(RecordRow)
                .where(RecordRow.file_id == file_id, RecordRow.deleted_at.is_(None))
                .order_by(RecordRow.created_at.desc(), RecordRow.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return None if row is None else to_record(row)

    async def find_deleted_by_file(self, file_id: int) -> Record | None:
        """引用这个文件、已删除的最新一条记录。"""
        row = (
            await self._session.execute(
                select(RecordRow)
                .where(RecordRow.file_id == file_id, RecordRow.deleted_at.is_not(None))
                .order_by(RecordRow.deleted_at.desc(), RecordRow.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return None if row is None else to_record(row)

    async def known_idempotency_keys(self, keys: Sequence[str]) -> set[str]:
        """这些幂等键里已经有记录的（含已删除的）。"""
        if not keys:
            return set()
        rows = await self._session.execute(
            select(RecordRow.idempotency_key).where(RecordRow.idempotency_key.in_(list(keys)))
        )
        return {str(key) for key in rows.scalars() if key is not None}

    async def save(self, record: Record) -> None:
        """保存可变字段（原文、类型、URL、文件、记下时间不会被改）。"""
        if record.id is None:
            raise ValueError("记录还没有 ID")
        await self._session.execute(
            update(RecordRow)
            .where(RecordRow.id == record.id)
            .values(**_mutable_values(record), updated_at=func.now())
        )

    def _filtered(self, query: RecordListQuery) -> Select[RecordRow]:
        stmt = select(RecordRow).where(RecordRow.deleted_at.is_(None))
        if query.kinds:
            stmt = stmt.where(RecordRow.kind.in_([k.value for k in query.kinds]))
        if query.tags:
            stmt = stmt.where(RecordRow.tags.contains(list(query.tags)))
        if query.since is not None:
            stmt = stmt.where(RecordRow.captured_at >= query.since)
        if query.until is not None:
            stmt = stmt.where(RecordRow.captured_at < query.until)
        if query.statuses:
            stmt = stmt.where(RecordRow.status.in_([s.value for s in query.statuses]))
        if query.exclude_origins:
            stmt = stmt.where(RecordRow.origin.not_in([o.value for o in query.exclude_origins]))
        return stmt

    async def list_page(self, query: RecordListQuery) -> RecordPage:
        """时间倒序分页。"""
        filtered = self._filtered(query)
        total = (
            await self._session.execute(select(func.count()).select_from(filtered.subquery()))
        ).scalar_one()
        rows = (
            await self._session.execute(
                filtered.order_by(RecordRow.captured_at.desc(), RecordRow.id.desc())
                .offset((query.page - 1) * query.page_size)
                .limit(query.page_size)
            )
        ).scalars()
        return RecordPage(items=[to_record(r) for r in rows], total=int(total))

    async def get_many(self, record_ids: Sequence[int]) -> dict[int, Record]:
        """批量取未删除的记录。"""
        if not record_ids:
            return {}
        rows = (
            await self._session.execute(
                select(RecordRow).where(
                    RecordRow.id.in_(list(record_ids)), RecordRow.deleted_at.is_(None)
                )
            )
        ).scalars()
        return {r.id: to_record(r) for r in rows}

    async def replace_chunks(self, record: Record, chunks: Sequence[Chunk]) -> None:
        """删掉旧分块，写入新分块（第 0 块带 A 权重的标题标签分词）。"""
        if record.id is None:
            raise ValueError("记录还没有 ID")
        await self.delete_chunks(record.id)
        if not chunks:
            return
        await self._session.execute(
            _INSERT_CHUNK,
            [
                {
                    "record_id": record.id,
                    "idx": chunk.idx,
                    "text": chunk.text,
                    "char_start": chunk.char_start,
                    "char_end": chunk.char_end,
                    "kind": record.kind.value,
                    "captured_at": record.captured_at,
                    "embedding": vector_literal(chunk.embedding),
                    "embed_model": chunk.embed_model,
                    "label_tokens": _tokens(chunk.label_tokens),
                    "text_tokens": _tokens(chunk.index_tokens),
                }
                for chunk in chunks
            ],
        )

    async def delete_chunks(self, record_id: int) -> None:
        """删除一条记录的全部分块。"""
        await self._session.execute(
            text("DELETE FROM chunks WHERE record_id = :id"), {"id": record_id}
        )

    async def update_head_chunk_labels(self, record_id: int, label_tokens: Sequence[str]) -> None:
        """只替换第 0 块 A 权重的部分（``ts_filter`` 保留 D 权重的正文分词）。"""
        await self._session.execute(
            text(
                "UPDATE chunks SET search_tsv = "
                "setweight(to_tsvector('simple', :labels), 'A') || ts_filter(search_tsv, '{d}') "
                "WHERE record_id = :id AND idx = 0"
            ),
            {"id": record_id, "labels": _tokens(label_tokens)},
        )

    async def tag_vocabulary(self, limit: int = 100) -> list[TagCount]:
        """已有标签，按使用次数降序。"""
        rows = await self._session.execute(
            text(
                "SELECT tag, count(*) AS n FROM records, unnest(tags) AS tag "
                "WHERE deleted_at IS NULL GROUP BY tag ORDER BY n DESC, tag LIMIT :limit"
            ),
            {"limit": limit},
        )
        return [TagCount(str(r.tag), int(r.n)) for r in rows]

    @staticmethod
    def _reindex_rows(rows: Any) -> list[ChunkForReindex]:
        return [
            ChunkForReindex(
                chunk_id=int(r.id),
                record_id=int(r.record_id),
                idx=int(r.idx),
                text=str(r.text),
                title=r.title,
                tags=tuple(r.tags or ()),
                summary=r.summary,
                album=AlbumRef.from_meta(r.album),
            )
            for r in rows
        ]

    async def chunks_needing_reindex(
        self, embed_model: str, after_id: int, limit: int
    ) -> list[ChunkForReindex]:
        """``embed_model`` 不是当前模型（含空向量）的分块。"""
        rows = await self._session.execute(
            text(
                _REINDEX_COLUMNS + "WHERE c.embed_model IS DISTINCT FROM :model AND c.id > :after "
                "ORDER BY c.id LIMIT :limit"
            ),
            {"model": embed_model, "after": after_id, "limit": limit},
        )
        return self._reindex_rows(rows)

    async def update_chunk_embeddings(self, rows: Sequence[ChunkEmbedding]) -> None:
        """批量写回向量。"""
        if not rows:
            return
        await self._session.execute(
            text(
                "UPDATE chunks SET embedding = CAST(CAST(:embedding AS text) AS vector), "
                "embed_model = :model WHERE id = :id"
            ),
            [
                {"id": r.chunk_id, "embedding": vector_literal(r.embedding), "model": r.embed_model}
                for r in rows
            ],
        )

    async def clear_embedding_warnings(self, embed_model: str) -> int:
        """全部分块都已是当前模型的记录，去掉 ``embedding_failed``。"""
        rows = await self._session.execute(
            text(
                "UPDATE records r SET warnings = array_remove(r.warnings, 'embedding_failed'), "
                "updated_at = now() WHERE 'embedding_failed' = ANY(r.warnings) AND NOT EXISTS ("
                "  SELECT 1 FROM chunks c WHERE c.record_id = r.id "
                "  AND c.embed_model IS DISTINCT FROM :model) RETURNING r.id"
            ),
            {"model": embed_model},
        )
        return len(rows.all())

    async def chunks_after(self, after_id: int, limit: int) -> list[ChunkForReindex]:
        """ID 大于 ``after_id`` 的分块。"""
        rows = await self._session.execute(
            text(_REINDEX_COLUMNS + "WHERE c.id > :after ORDER BY c.id LIMIT :limit"),
            {"after": after_id, "limit": limit},
        )
        return self._reindex_rows(rows)

    async def update_chunk_tokens(self, rows: Sequence[ChunkTokens]) -> None:
        """批量重写 ``search_tsv``。"""
        if not rows:
            return
        await self._session.execute(
            text(
                "UPDATE chunks SET search_tsv = "
                "setweight(to_tsvector('simple', :labels), 'A') || "
                "setweight(to_tsvector('simple', :tokens), 'D') WHERE id = :id"
            ),
            [
                {
                    "id": r.chunk_id,
                    "labels": _tokens(r.label_tokens),
                    "tokens": _tokens(r.text_tokens),
                }
                for r in rows
            ],
        )

    async def attach_file(self, file_id: int) -> None:
        """在本事务里把文件标成已挂接。"""
        try:
            await self._files.attach(self._session, file_id)
        except StoredFileNotFoundError as err:
            raise RecordFileMissingError from err

    async def purge_deleted(self, before: datetime) -> tuple[int, list[int]]:
        """物理删除删除时间早于 ``before`` 的记录，返回条数和引用过的文件 ID。"""
        rows = (
            await self._session.execute(
                delete(RecordRow)
                .where(RecordRow.deleted_at.is_not(None), RecordRow.deleted_at < before)
                .returning(RecordRow.file_id, RecordRow.meta)
            )
        ).all()
        file_ids: list[int] = []
        for file_id, meta in rows:
            if file_id is not None:
                file_ids.append(int(file_id))
            web = meta.get("web") if isinstance(meta, dict) else None
            web_file = web.get("fileId") if isinstance(web, dict) else None
            if isinstance(web_file, int):
                file_ids.append(web_file)
        return len(rows), file_ids

    async def is_file_referenced(self, file_id: int) -> bool:
        """还有没有记录引用这个文件。"""
        found = await self._session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM records WHERE file_id = :id "
                "OR (meta -> 'web' ->> 'fileId') = :id_text)"
            ),
            {"id": file_id, "id_text": str(file_id)},
        )
        return bool(found.scalar_one())

    async def all_for_export(self) -> list[Record]:
        """全部未删除的记录。"""
        rows = (
            await self._session.execute(
                select(RecordRow)
                .where(RecordRow.deleted_at.is_(None))
                .order_by(RecordRow.captured_at, RecordRow.id)
            )
        ).scalars()
        return [to_record(r) for r in rows]
