"""用例：照片相册（照片相册设计 §4、§6）。

- ``OrganizeAlbums``：整理任务 ``records.organize_albums`` 的主体：登记新照片 → 删掉空相册 → 分批交给模型分组。
- ``StartOrganizeAlbums``：「现在整理」，入队整理任务。
- ``ListAlbums``、``GetAlbum``：相册列表和详情。
- ``RenameAlbum``、``RemoveAlbumPhoto``、``DissolveAlbum``：用户改名、移出照片、解散相册。

相册的名字和摘要写进成员记录的 ``meta.album``，并拼进第 0 块的标签分词，检索时能按相册名找到照片。
模型调用都在事务外；每批照片的落库是一个事务。
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import batched
from zoneinfo import ZoneInfo

from ..domain.albums import (
    Album,
    AlbumId,
    PhotoForPlanning,
    PhotoState,
    find_duplicates,
    make_batches,
    select_loose,
    split_sessions,
    stack_photos,
    validate_plan,
)
from ..domain.errors import AlbumNotFoundError, AlbumPhotoNotFoundError, RecordFileMissingError
from ..domain.model import Record, RecordId
from .config import RecordsConfig
from .errors import PermanentProcessingError
from .ports import (
    ALBUM_SUBJECT_TYPE,
    ORGANIZE_ALBUMS_DEDUPE_KEY,
    ORGANIZE_ALBUMS_JOB,
    AlbumPlanner,
    Clock,
    FileStore,
    PhotoInspection,
    PhotoInspector,
    PlanningRequest,
    Tokenizer,
    UnitOfWork,
    UnitOfWorkFactory,
    UserContext,
)

logger = logging.getLogger(__name__)

FALLBACK_PHOTO_TITLE = "图片"
ORGANIZE_MAX_ATTEMPTS = 3
MAX_FUTURE_TAKEN_AT = timedelta(days=1)
"""EXIF 拍摄时间比现在晚超过这么久，说明相机时钟不对，不用。"""


# ---------------------------------------------------------------------------
# 共用：把相册信息同步到成员记录
# ---------------------------------------------------------------------------


async def _sync_records(
    uow: UnitOfWork, tokenizer: Tokenizer, album: Album | None, record_ids: Sequence[RecordId]
) -> None:
    """更新这些记录的 ``meta.album``，有变化的重算第 0 块的标签分词（不重算向量）。"""
    ref = None if album is None else album.ref()
    for record_id in record_ids:
        record = await uow.records.find(record_id, for_update=True)
        if record is None or record.is_deleted or not record.assign_album(ref):
            continue
        await uow.records.save(record)
        labels = record.search_labels()
        tokens = await tokenizer.for_index(labels) if labels else []
        await uow.records.update_head_chunk_labels(record_id, tokens)


async def _refresh_album(uow: UnitOfWork, tokenizer: Tokenizer, album_id: AlbumId) -> Album | None:
    """照片有变化后：重算时间范围和重复照片，同步成员记录；没有照片了就删掉相册（返回 None）。"""
    album = await uow.albums.get(album_id, for_update=True)
    members = await uow.albums.members(album_id)
    if not members:
        await uow.albums.delete(album_id)
        await uow.events.append("records.album.deleted", ALBUM_SUBJECT_TYPE, str(album_id), {})
        return None
    album.fit_span(m.shot_at for m in members)
    await uow.albums.set_duplicates(find_duplicates(members))
    await uow.albums.save(album)
    await _sync_records(uow, tokenizer, album, [m.record_id for m in members])
    return album


# ---------------------------------------------------------------------------
# 整理
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OrganizeResult:
    """一次整理的结果。"""

    registered: int = 0
    """新登记的照片。"""
    planned: int = 0
    """交给模型的照片（含再看一次的零散照片）。"""
    grouped: int = 0
    """放进相册的照片。"""
    created: int = 0
    extended: int = 0
    """加了新照片的已有相册。"""
    removed_empty: int = 0

    def __add__(self, other: "OrganizeResult") -> "OrganizeResult":
        """累加。"""
        return OrganizeResult(
            registered=self.registered + other.registered,
            planned=self.planned + other.planned,
            grouped=self.grouped + other.grouped,
            created=self.created + other.created,
            extended=self.extended + other.extended,
            removed_empty=self.removed_empty + other.removed_empty,
        )


class OrganizeAlbums:
    """登记新照片 → 删掉空相册 → 分批交给模型分组（照片相册设计 §4）。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        files: FileStore,
        inspector: PhotoInspector,
        planner: AlbumPlanner,
        tokenizer: Tokenizer,
        user: UserContext,
        clock: Clock,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._files = files
        self._inspector = inspector
        self._planner = planner
        self._tokenizer = tokenizer
        self._user = user
        self._clock = clock
        self._config = config

    async def __call__(self) -> OrganizeResult:
        """执行一次整理。

        某一批模型输出两次都不合格时，这批照片标为零散，继续整理其它批次。

        Raises:
            TransientProcessingError: 模型服务暂时不可用（已落库的批次不受影响，任务稍后重试）。
        """
        zone = await self._user.timezone()
        result = OrganizeResult(removed_empty=await self._remove_empty())
        for _ in range(self._config.albums_max_rounds_per_run):
            registered = await self._register(zone)
            result += OrganizeResult(registered=registered)
            result += await self._plan(zone)
            if registered < self._config.albums_max_photos_per_run:
                break
        logger.info(
            "整理照片：登记 %s 张，交给模型 %s 张，归进相册 %s 张（新建 %s 个、扩充 %s 个），删除空相册 %s 个",
            result.registered,
            result.planned,
            result.grouped,
            result.created,
            result.extended,
            result.removed_empty,
        )
        return result

    # -- 1. 登记 -----------------------------------------------------------------

    async def _inspect(self, record: Record, zone: ZoneInfo) -> PhotoInspection:
        if record.file_id is None:
            return PhotoInspection(dhash=None, taken_at=None)
        try:
            data = await self._files.read(record.file_id)
        except RecordFileMissingError:
            logger.warning("记录 %s 的原文件丢失，按没有拍摄时间登记", record.id)
            return PhotoInspection(dhash=None, taken_at=None)
        inspection = await self._inspector.inspect(data, zone=zone)
        if (
            inspection.taken_at is not None
            and inspection.taken_at > self._clock.now() + MAX_FUTURE_TAKEN_AT
        ):
            return PhotoInspection(dhash=inspection.dhash, taken_at=None)
        return inspection

    async def _register(self, zone: ZoneInfo) -> int:
        """读原文件算 dHash、补拍摄时间，登记为 ``new``；每 50 张提交一次。"""
        async with self._uow() as uow:
            records = await uow.albums.unregistered_images(self._config.albums_max_photos_per_run)
        for chunk in batched(records, self._config.albums_register_chunk):
            inspected = [(record, await self._inspect(record, zone)) for record in chunk]
            async with self._uow() as uow:
                for record, inspection in inspected:
                    assert record.id is not None  # noqa: S101  读出来的记录都有 ID
                    shot_at = record.taken_at or inspection.taken_at or record.captured_at
                    await uow.albums.register(record.id, shot_at, inspection.dhash)
                    if record.taken_at is None and inspection.taken_at is not None:
                        current = await uow.records.find(record.id, for_update=True)
                        if current is not None and current.fill_taken_at(inspection.taken_at):
                            await uow.records.save(current)
                await uow.commit()
        return len(records)

    # -- 2. 空相册 ---------------------------------------------------------------

    async def _remove_empty(self) -> int:
        async with self._uow() as uow:
            empty = await uow.albums.empty_albums()
            for album_id in empty:
                await uow.albums.delete(album_id)
                await uow.events.append(
                    "records.album.deleted", ALBUM_SUBJECT_TYPE, str(album_id), {"empty": True}
                )
            await uow.commit()
        return len(empty)

    # -- 3. 分组 -----------------------------------------------------------------

    async def _plan(self, zone: ZoneInfo) -> OrganizeResult:
        window = self._config.albums_loose_window
        async with self._uow() as uow:
            new = await uow.albums.open_photos(PhotoState.NEW)
            if not new:
                return OrganizeResult()
            nearby = await uow.albums.open_photos(
                PhotoState.LOOSE, since=new[0].shot_at - window, until=new[-1].shot_at + window
            )
        photos = [*new, *select_loose(new, nearby, window)]
        result = OrganizeResult()
        for batch in make_batches(split_sessions(photos), self._config.albums_batch_size):
            try:
                result += await self._plan_batch(batch, zone)
            except PermanentProcessingError as err:
                # 这一批模型怎么都给不出合格的分组：先当作零散照片，不让它卡住以后的整理
                ids = [p.record_id for session in batch for p in session]
                logger.warning("这批照片分组失败，先标为零散（%s 张）：%s", len(ids), err)
                async with self._uow() as uow:
                    await uow.albums.mark_loose(ids)
                    await uow.commit()
        return result

    async def _plan_batch(
        self, sessions: Sequence[Sequence[PhotoForPlanning]], zone: ZoneInfo
    ) -> OrganizeResult:
        photos = [p for session in sessions for p in session]
        shots: dict[RecordId, datetime] = {p.record_id: p.shot_at for p in photos}
        reach = self._config.albums_candidate_window
        async with self._uow() as uow:
            candidates = await uow.albums.candidate_albums(
                min(shots.values()) - reach,
                max(shots.values()) + reach,
                self._config.albums_max_candidates,
            )
        proposals = await self._planner.plan(
            PlanningRequest(
                sessions=tuple(tuple(s) for s in sessions),
                albums=tuple(candidates),
                timezone=zone.key,
            )
        )
        plan = validate_plan(
            proposals, shots=shots, candidate_ids={c.id for c in candidates}, zone=zone
        )
        created = extended = 0
        grouped: set[RecordId] = set()
        async with self._uow() as uow:
            touched: list[AlbumId] = []
            for item in plan:
                if item.album_id is None:
                    album = await uow.albums.add(
                        Album.create(item.title, item.summary, [shots[i] for i in item.photo_ids])
                    )
                    event = "records.album.created"
                else:
                    try:
                        album = await uow.albums.get(item.album_id, for_update=True)
                    except AlbumNotFoundError:  # 模型分组期间被解散了
                        continue
                    album.absorb(title=item.title, summary=item.summary)
                    await uow.albums.save(album)
                    event = "records.album.extended"
                assert album.id is not None  # noqa: S101  已保存的相册
                assigned = await uow.albums.assign(album.id, item.photo_ids)
                grouped.update(assigned)
                touched.append(album.id)
                if assigned:
                    if item.album_id is None:
                        created += 1
                    else:
                        extended += 1
                    await uow.events.append(
                        event, ALBUM_SUBJECT_TYPE, str(album.id), {"photos": len(assigned)}
                    )
            await uow.albums.mark_loose([i for i in shots if i not in grouped])
            for album_id in touched:
                await _refresh_album(uow, self._tokenizer, album_id)
            await uow.commit()
        return OrganizeResult(
            planned=len(photos), grouped=len(grouped), created=created, extended=extended
        )


class StartOrganizeAlbums:
    """「现在整理」：入队整理任务。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self) -> bool:
        """入队；已有整理任务在排队或执行时返回 False。"""
        async with self._uow() as uow:
            job_id = await uow.jobs.enqueue(
                ORGANIZE_ALBUMS_JOB,
                {},
                dedupe_key=ORGANIZE_ALBUMS_DEDUPE_KEY,
                max_attempts=ORGANIZE_MAX_ATTEMPTS,
            )
            await uow.commit()
        return job_id is not None


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlbumSummaryView:
    """相册列表的一项。"""

    id: AlbumId
    title: str
    summary: str
    started_at: datetime
    ended_at: datetime
    photo_count: int
    """不含折叠的重复照片。"""
    cover_record_id: RecordId | None


@dataclass(frozen=True)
class AlbumListView:
    """一页相册。"""

    items: list[AlbumSummaryView]
    total: int
    page: int
    page_size: int
    organizing: bool
    """整理任务是否在排队或执行。"""


@dataclass(frozen=True)
class AlbumPhotoView:
    """相册里显示的一张照片。"""

    record_id: RecordId
    title: str
    shot_at: datetime
    duplicates: tuple[RecordId, ...]
    """折叠在这张下面的重复照片。"""


@dataclass(frozen=True)
class AlbumDetailView:
    """相册详情。"""

    id: AlbumId
    title: str
    summary: str
    title_by_user: bool
    started_at: datetime
    ended_at: datetime
    photos: list[AlbumPhotoView]


class ListAlbums:
    """相册列表：按结束时间倒序。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, page: int, page_size: int) -> AlbumListView:
        """一页相册。"""
        async with self._uow() as uow:
            albums, total = await uow.albums.list_page(page, page_size)
            items: list[AlbumSummaryView] = []
            for album in albums:
                assert album.id is not None  # noqa: S101  读出来的相册都有 ID
                stacks = stack_photos(await uow.albums.members(album.id))
                items.append(
                    AlbumSummaryView(
                        id=album.id,
                        title=album.title,
                        summary=album.summary,
                        started_at=album.started_at,
                        ended_at=album.ended_at,
                        photo_count=len(stacks),
                        cover_record_id=stacks[0].photo.record_id if stacks else None,
                    )
                )
            organizing = await uow.albums.organizing()
        return AlbumListView(items, total, page, page_size, organizing)


async def _detail(uow: UnitOfWork, album_id: AlbumId) -> AlbumDetailView:
    album = await uow.albums.get(album_id)
    stacks = stack_photos(await uow.albums.members(album_id))
    return AlbumDetailView(
        id=album_id,
        title=album.title,
        summary=album.summary,
        title_by_user=album.title_by_user,
        started_at=album.started_at,
        ended_at=album.ended_at,
        photos=[
            AlbumPhotoView(
                record_id=s.photo.record_id,
                title=s.photo.title or FALLBACK_PHOTO_TITLE,
                shot_at=s.photo.shot_at,
                duplicates=tuple(d.record_id for d in s.duplicates),
            )
            for s in stacks
        ],
    )


class GetAlbum:
    """相册详情：照片按拍摄时间正序，重复的折叠在最早那张下面。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, album_id: AlbumId) -> AlbumDetailView:
        """详情。

        Raises:
            AlbumNotFoundError: 不存在。
        """
        async with self._uow() as uow:
            return await _detail(uow, album_id)


# ---------------------------------------------------------------------------
# 用户操作
# ---------------------------------------------------------------------------


class RenameAlbum:
    """改名；之后自动整理不再改标题。成员记录的检索标签随之更新。"""

    def __init__(self, uow: UnitOfWorkFactory, tokenizer: Tokenizer) -> None:
        self._uow = uow
        self._tokenizer = tokenizer

    async def __call__(self, album_id: AlbumId, title: str) -> AlbumDetailView:
        """执行。

        Raises:
            AlbumNotFoundError: 不存在。
            InvalidAlbumError: 标题为空或超过 30 字。
        """
        async with self._uow() as uow:
            album = await uow.albums.get(album_id, for_update=True)
            before = album.title
            album.rename(title)
            await uow.albums.save(album)
            members = await uow.albums.members(album_id)
            await _sync_records(uow, self._tokenizer, album, [m.record_id for m in members])
            await uow.events.append(
                "records.album.renamed",
                ALBUM_SUBJECT_TYPE,
                str(album_id),
                {"before": before, "after": album.title},
            )
            await uow.commit()
            return await _detail(uow, album_id)


@dataclass(frozen=True)
class RemovePhotoResult:
    """移出照片的结果。"""

    removed: list[RecordId]
    """移出的照片（含折叠在它下面的重复照片）。"""
    album_deleted: bool
    """相册空了，已删除。"""


class RemoveAlbumPhoto:
    """移出一张照片（连同折叠在它下面的重复照片）；以后自动整理不再动它们。"""

    def __init__(self, uow: UnitOfWorkFactory, tokenizer: Tokenizer) -> None:
        self._uow = uow
        self._tokenizer = tokenizer

    async def __call__(self, album_id: AlbumId, record_id: RecordId) -> RemovePhotoResult:
        """执行。

        Raises:
            AlbumNotFoundError: 相册不存在。
            AlbumPhotoNotFoundError: 照片不在这个相册里。
        """
        async with self._uow() as uow:
            await uow.albums.get(album_id, for_update=True)
            members = await uow.albums.members(album_id)
            stack = next((s for s in stack_photos(members) if s.photo.record_id == record_id), None)
            if stack is None:
                raise AlbumPhotoNotFoundError(album_id, record_id)
            removed = [record_id, *(d.record_id for d in stack.duplicates)]
            await uow.albums.exclude(removed)
            await _sync_records(uow, self._tokenizer, None, removed)
            remaining = await _refresh_album(uow, self._tokenizer, album_id)
            await uow.events.append(
                "records.album.photos_removed",
                ALBUM_SUBJECT_TYPE,
                str(album_id),
                {"recordIds": removed},
            )
            await uow.commit()
        return RemovePhotoResult(removed=removed, album_deleted=remaining is None)


@dataclass(frozen=True)
class DissolveResult:
    """解散的结果。"""

    album_id: AlbumId
    photos: int
    """移出的照片数（含重复）。"""


class DissolveAlbum:
    """解散相册：照片全部移出，以后自动整理不再动它们。"""

    def __init__(self, uow: UnitOfWorkFactory, tokenizer: Tokenizer) -> None:
        self._uow = uow
        self._tokenizer = tokenizer

    async def __call__(self, album_id: AlbumId) -> DissolveResult:
        """执行。

        Raises:
            AlbumNotFoundError: 不存在。
        """
        async with self._uow() as uow:
            album = await uow.albums.get(album_id, for_update=True)
            record_ids = [m.record_id for m in await uow.albums.members(album_id)]
            await uow.albums.exclude(record_ids)
            await _sync_records(uow, self._tokenizer, None, record_ids)
            await uow.albums.delete(album_id)
            await uow.events.append(
                "records.album.dissolved",
                ALBUM_SUBJECT_TYPE,
                str(album_id),
                {"title": album.title, "photos": len(record_ids)},
            )
            await uow.commit()
        return DissolveResult(album_id=album_id, photos=len(record_ids))
