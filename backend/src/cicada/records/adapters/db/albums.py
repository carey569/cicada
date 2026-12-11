"""``AlbumRepository`` 的 SQLAlchemy 实现（照片相册设计 §3）。

照片只按未删除的记录读写；已删除记录留下的 ``album_photos`` 行在删相册时一并解除。
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import exists, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.records.app.extraction import parse_image_content
from cicada.records.app.ports import ORGANIZE_ALBUMS_JOB, CandidateAlbum
from cicada.records.domain.albums import (
    Album,
    AlbumId,
    AlbumPhoto,
    PhotoForPlanning,
    PhotoState,
)
from cicada.records.domain.errors import AlbumNotFoundError
from cicada.records.domain.model import Record, RecordId

from .models import AlbumPhotoRow, AlbumRow, RecordRow
from .repository import to_record

PLANNING_CONTENT_CHARS = 20_000
"""读给模型看的正文时最多取这么多字（图片的正文是图片文字 + 画面描述，通常远小于这个数）。"""
SAMPLE_TITLES = 5
_OPEN_STATES = (PhotoState.NEW.value, PhotoState.LOOSE.value)


def _to_album(row: AlbumRow) -> Album:
    return Album(
        id=row.id,
        title=row.title,
        summary=row.summary,
        started_at=row.started_at,
        ended_at=row.ended_at,
        title_by_user=row.title_by_user,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_photo(row: Any) -> AlbumPhoto:
    return AlbumPhoto(
        record_id=int(row.record_id),
        album_id=None if row.album_id is None else int(row.album_id),
        state=PhotoState(row.state),
        shot_at=row.shot_at,
        dhash=None if row.dhash is None else int(row.dhash),
        duplicate_of=None if row.duplicate_of is None else int(row.duplicate_of),
        file_id=None if row.file_id is None else int(row.file_id),
        title=str(row.title or ""),
    )


def _image_type(meta: object) -> str:
    image = meta.get("image") if isinstance(meta, dict) else None
    value = image.get("imageType") if isinstance(image, dict) else None
    return value if isinstance(value, str) and value else "other"


_PHOTO_COLUMNS = (
    AlbumPhotoRow.record_id,
    AlbumPhotoRow.album_id,
    AlbumPhotoRow.state,
    AlbumPhotoRow.shot_at,
    AlbumPhotoRow.dhash,
    AlbumPhotoRow.duplicate_of,
    RecordRow.file_id,
    RecordRow.title,
)


class SqlAlbumRepository:
    """``albums``、``album_photos`` 两张表；绑定在 UoW 的 session 上。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- 登记与整理 -------------------------------------------------------------

    async def unregistered_images(self, limit: int) -> list[Record]:
        """还没登记、已加工完成、未删除的图片记录，按记下时间升序。"""
        registered = exists().where(AlbumPhotoRow.record_id == RecordRow.id)
        rows = (
            await self._session.execute(
                select(RecordRow)
                .where(
                    RecordRow.kind == "image",
                    RecordRow.status == "ready",
                    RecordRow.deleted_at.is_(None),
                    ~registered,
                )
                .order_by(RecordRow.captured_at, RecordRow.id)
                .limit(limit)
            )
        ).scalars()
        return [to_record(row) for row in rows]

    async def register(self, record_id: RecordId, shot_at: datetime, dhash: int | None) -> None:
        """登记一张新照片；已经登记过的不变。"""
        await self._session.execute(
            text(
                "INSERT INTO album_photos (record_id, state, shot_at, dhash) "
                "VALUES (:record_id, 'new', :shot_at, :dhash) ON CONFLICT (record_id) DO NOTHING"
            ),
            {"record_id": record_id, "shot_at": shot_at, "dhash": dhash},
        )

    async def open_photos(
        self,
        state: PhotoState,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[PhotoForPlanning]:
        """某个状态的照片（带给模型看的标题、说明、画面描述和图片文字），按时间升序。"""
        stmt = (
            select(
                AlbumPhotoRow.record_id,
                AlbumPhotoRow.shot_at,
                AlbumPhotoRow.state,
                RecordRow.title,
                RecordRow.raw_text,
                func.left(func.coalesce(RecordRow.content, ""), PLANNING_CONTENT_CHARS).label(
                    "content"
                ),
                RecordRow.meta,
            )
            .join(RecordRow, RecordRow.id == AlbumPhotoRow.record_id)
            .where(AlbumPhotoRow.state == state.value, RecordRow.deleted_at.is_(None))
            .order_by(AlbumPhotoRow.shot_at, AlbumPhotoRow.record_id)
        )
        if since is not None:
            stmt = stmt.where(AlbumPhotoRow.shot_at >= since)
        if until is not None:
            stmt = stmt.where(AlbumPhotoRow.shot_at <= until)
        photos: list[PhotoForPlanning] = []
        for row in await self._session.execute(stmt):
            ocr_text, description = parse_image_content(str(row.content))
            photos.append(
                PhotoForPlanning(
                    record_id=int(row.record_id),
                    shot_at=row.shot_at,
                    state=PhotoState(row.state),
                    image_type=_image_type(row.meta),
                    title=str(row.title or ""),
                    note=str(row.raw_text or "").strip(),
                    description=description,
                    ocr_text=ocr_text,
                )
            )
        return photos

    async def candidate_albums(
        self, since: datetime, until: datetime, limit: int
    ) -> list[CandidateAlbum]:
        """时间范围和 ``[since, until]`` 有重叠、还有照片的相册，按结束时间倒序。"""
        rows = (
            await self._session.execute(
                select(AlbumRow)
                .where(AlbumRow.started_at <= until, AlbumRow.ended_at >= since)
                .order_by(AlbumRow.ended_at.desc(), AlbumRow.id.desc())
                .limit(limit)
            )
        ).scalars()
        candidates: list[CandidateAlbum] = []
        for row in list(rows):
            members = await self.members(row.id)
            if not members:
                continue
            candidates.append(
                CandidateAlbum(
                    id=row.id,
                    title=row.title,
                    summary=row.summary,
                    started_at=row.started_at,
                    ended_at=row.ended_at,
                    photo_count=len(members),
                    sample_titles=tuple(m.title for m in members[:SAMPLE_TITLES] if m.title),
                )
            )
        return candidates

    # -- 相册 -------------------------------------------------------------------

    async def get(self, album_id: AlbumId, *, for_update: bool = False) -> Album:
        """按 ID 取。"""
        stmt = select(AlbumRow).where(AlbumRow.id == album_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (
            await self._session.execute(stmt.execution_options(populate_existing=True))
        ).scalar_one_or_none()
        if row is None:
            raise AlbumNotFoundError(album_id)
        return _to_album(row)

    async def add(self, album: Album) -> Album:
        """插入并返回带 ID 的相册。"""
        row = AlbumRow(
            title=album.title,
            summary=album.summary,
            title_by_user=album.title_by_user,
            started_at=album.started_at,
            ended_at=album.ended_at,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return _to_album(row)

    async def save(self, album: Album) -> None:
        """保存标题、摘要、时间范围。"""
        if album.id is None:
            raise ValueError("相册还没有 ID")
        await self._session.execute(
            update(AlbumRow)
            .where(AlbumRow.id == album.id)
            .values(
                title=album.title,
                summary=album.summary,
                title_by_user=album.title_by_user,
                started_at=album.started_at,
                ended_at=album.ended_at,
                updated_at=func.now(),
            )
        )

    async def delete(self, album_id: AlbumId) -> None:
        """删除相册；已删除记录留下的照片行一并解除。"""
        await self._session.execute(
            text(
                "UPDATE album_photos SET album_id = NULL, state = 'excluded', duplicate_of = NULL, "
                "updated_at = now() WHERE album_id = :album_id"
            ),
            {"album_id": album_id},
        )
        await self._session.execute(
            text("DELETE FROM albums WHERE id = :album_id"), {"album_id": album_id}
        )

    # -- 照片 -------------------------------------------------------------------

    async def assign(self, album_id: AlbumId, record_ids: Sequence[RecordId]) -> list[RecordId]:
        """把 ``new`` / ``loose`` 的照片放进相册，返回实际放进去的。"""
        if not record_ids:
            return []
        rows = await self._session.execute(
            text(
                "UPDATE album_photos SET album_id = :album_id, state = 'grouped', "
                "duplicate_of = NULL, updated_at = now() "
                "WHERE record_id = ANY(:ids) AND state = ANY(:open) RETURNING record_id"
            ),
            {"album_id": album_id, "ids": list(record_ids), "open": list(_OPEN_STATES)},
        )
        return [int(r.record_id) for r in rows]

    async def mark_loose(self, record_ids: Sequence[RecordId]) -> None:
        """``new`` / ``loose`` 的照片改为 ``loose``。"""
        if not record_ids:
            return
        await self._session.execute(
            text(
                "UPDATE album_photos SET state = 'loose', updated_at = now() "
                "WHERE record_id = ANY(:ids) AND state = ANY(:open)"
            ),
            {"ids": list(record_ids), "open": list(_OPEN_STATES)},
        )

    async def exclude(self, record_ids: Sequence[RecordId]) -> None:
        """改为 ``excluded``，移出相册，清掉重复标记。"""
        if not record_ids:
            return
        await self._session.execute(
            text(
                "UPDATE album_photos SET state = 'excluded', album_id = NULL, duplicate_of = NULL, "
                "updated_at = now() WHERE record_id = ANY(:ids)"
            ),
            {"ids": list(record_ids)},
        )

    async def set_duplicates(self, duplicates: Mapping[RecordId, RecordId | None]) -> None:
        """写回重复标记。"""
        if not duplicates:
            return
        await self._session.execute(
            text(
                "UPDATE album_photos SET duplicate_of = :duplicate_of, updated_at = now() "
                "WHERE record_id = :record_id AND duplicate_of IS DISTINCT FROM :duplicate_of"
            ),
            [{"record_id": r, "duplicate_of": d} for r, d in duplicates.items()],
        )

    async def photo(self, record_id: RecordId) -> AlbumPhoto | None:
        """一张照片的整理信息（记录已删除时为 None）。"""
        row = (
            await self._session.execute(
                select(*_PHOTO_COLUMNS)
                .join(RecordRow, RecordRow.id == AlbumPhotoRow.record_id)
                .where(AlbumPhotoRow.record_id == record_id, RecordRow.deleted_at.is_(None))
            )
        ).one_or_none()
        return None if row is None else _to_photo(row)

    async def members(self, album_id: AlbumId) -> list[AlbumPhoto]:
        """相册里未删除的照片，按拍摄时间升序。"""
        rows = await self._session.execute(
            select(*_PHOTO_COLUMNS)
            .join(RecordRow, RecordRow.id == AlbumPhotoRow.record_id)
            .where(AlbumPhotoRow.album_id == album_id, RecordRow.deleted_at.is_(None))
            .order_by(AlbumPhotoRow.shot_at, AlbumPhotoRow.record_id)
        )
        return [_to_photo(r) for r in rows]

    async def empty_albums(self) -> list[AlbumId]:
        """没有任何未删除照片的相册。"""
        rows = await self._session.execute(
            text(
                "SELECT a.id FROM albums a WHERE NOT EXISTS ("
                "SELECT 1 FROM album_photos p JOIN records r ON r.id = p.record_id "
                "WHERE p.album_id = a.id AND r.deleted_at IS NULL) ORDER BY a.id"
            )
        )
        return [int(r.id) for r in rows]

    async def list_page(self, page: int, page_size: int) -> tuple[list[Album], int]:
        """还有照片的相册，按结束时间倒序分页。"""
        has_photos = (
            exists()
            .where(AlbumPhotoRow.album_id == AlbumRow.id)
            .where(RecordRow.id == AlbumPhotoRow.record_id, RecordRow.deleted_at.is_(None))
        )
        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(AlbumRow).where(has_photos)
                )
            ).scalar_one()
        )
        rows = (
            await self._session.execute(
                select(AlbumRow)
                .where(has_photos)
                .order_by(AlbumRow.ended_at.desc(), AlbumRow.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars()
        return [_to_album(row) for row in rows], total

    async def organizing(self) -> bool:
        """整理任务是否在排队或执行。"""
        found = await self._session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM jobs WHERE type = :type "
                "AND status IN ('queued', 'running'))"
            ),
            {"type": ORGANIZE_ALBUMS_JOB},
        )
        return bool(found.scalar_one())
