"""相册（照片定期整理）的领域模型和规则（照片相册设计 §3、§4）。只依赖标准库。

- ``Album``：相册；用户改过名后，自动整理不再改标题。
- ``PhotoState``：照片在整理中的状态。
- ``split_sessions`` / ``make_batches`` / ``select_loose``：把照片按时间切成段、装成批次。
- ``validate_plan``：校验模型给的分组。
- ``find_duplicates`` / ``stack_photos``：重复照片的判断和折叠。
"""

from bisect import bisect_left
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from enum import StrEnum

from .errors import InvalidAlbumError
from .model import AlbumRef, FileId, RecordId

type AlbumId = int

MAX_ALBUM_TITLE_CHARS = 30
MAX_ALBUM_SUMMARY_CHARS = 300
MIN_NEW_ALBUM_PHOTOS = 2
MAX_NEW_ALBUM_SPAN = timedelta(days=14)
"""新相册里最早和最晚一张相隔不超过这么久（往已有相册里加照片不受限，长期的事会逐步增长）。"""
SESSION_GAP = timedelta(hours=3)
"""相邻两张相隔超过这么久就切成两段。"""
DUPLICATE_MAX_DISTANCE = 6
"""两张照片 dHash 的汉明距离不超过这么多，视为几乎一样。"""
DUPLICATE_MAX_INTERVAL = timedelta(minutes=10)
"""几乎一样的两张照片，拍摄时间相差不超过这么久才算重复（连拍）。"""
_HASH_MASK = (1 << 64) - 1


class PhotoState(StrEnum):
    """照片在整理中的状态。"""

    NEW = "new"
    """已登记，还没交给模型。"""
    LOOSE = "loose"
    """模型看过，没归进任何相册；附近有新照片时再参与一次。"""
    GROUPED = "grouped"
    """在某个相册里。"""
    EXCLUDED = "excluded"
    """用户移出相册或解散了相册，永不自动归组。"""


def normalize_album_title(title: str) -> str:
    """合并连续空白、去掉首尾空白，截到 30 字；可能返回空串。"""
    return " ".join(title.split())[:MAX_ALBUM_TITLE_CHARS]


def _clean_summary(summary: str) -> str:
    return " ".join(summary.split())[:MAX_ALBUM_SUMMARY_CHARS]


def fallback_album_title(started_at: datetime, zone: tzinfo) -> str:
    """模型没给标题时的兜底：最早一张照片的日期，如「2026 年 12 月 5 日」。"""
    local = started_at.astimezone(zone)
    return f"{local.year} 年 {local.month} 月 {local.day} 日"


@dataclass
class Album:
    """一个相册。照片和相册的归属存在照片那边（``album_photos``）。"""

    id: AlbumId | None
    title: str
    summary: str
    started_at: datetime
    """相册里最早一张照片的拍摄时间。"""
    ended_at: datetime
    """最晚一张。"""
    title_by_user: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def create(cls, title: str, summary: str, shots: Sequence[datetime]) -> "Album":
        """整理时新建相册。

        Raises:
            InvalidAlbumError: 没有照片或标题为空。
        """
        if not shots:
            raise InvalidAlbumError("相册至少要有一张照片")
        cleaned = normalize_album_title(title)
        if not cleaned:
            raise InvalidAlbumError("相册标题不能为空")
        return cls(
            id=None,
            title=cleaned,
            summary=_clean_summary(summary),
            started_at=min(shots),
            ended_at=max(shots),
        )

    def ref(self) -> AlbumRef:
        """写进记录 ``meta.album`` 的引用。"""
        if self.id is None:
            raise ValueError("相册还没有 ID")
        return AlbumRef(self.id, self.title, self.summary)

    def rename(self, title: str) -> bool:
        """用户改名；之后自动整理不再改标题。返回标题是否变了。

        Raises:
            InvalidAlbumError: 标题为空或超过 30 字。
        """
        cleaned = " ".join(title.split())
        if not cleaned:
            raise InvalidAlbumError("相册标题不能为空")
        if len(cleaned) > MAX_ALBUM_TITLE_CHARS:
            raise InvalidAlbumError(f"相册标题不能超过 {MAX_ALBUM_TITLE_CHARS} 字")
        changed = cleaned != self.title
        self.title = cleaned
        self.title_by_user = True
        return changed

    def absorb(self, *, title: str, summary: str) -> None:
        """自动整理往相册里加了照片：用户改过名的不改标题；给了新摘要就换成新的。"""
        cleaned = normalize_album_title(title)
        if cleaned and not self.title_by_user:
            self.title = cleaned
        new_summary = _clean_summary(summary)
        if new_summary:
            self.summary = new_summary

    def fit_span(self, shots: Iterable[datetime]) -> None:
        """按现有照片重算时间范围（没有照片时不变）。"""
        times = list(shots)
        if times:
            self.started_at = min(times)
            self.ended_at = max(times)


# ---------------------------------------------------------------------------
# 照片
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlbumPhoto:
    """参与整理的一张照片（只含未删除的记录）。"""

    record_id: RecordId
    album_id: AlbumId | None
    state: PhotoState
    shot_at: datetime
    """整理用的时间：拍摄时间，没有时用记下的时间。"""
    dhash: int | None
    duplicate_of: RecordId | None
    file_id: FileId | None
    title: str = ""


@dataclass(frozen=True)
class PhotoForPlanning:
    """交给模型分组的一张照片。"""

    record_id: RecordId
    shot_at: datetime
    state: PhotoState
    image_type: str
    """``photo``、``screenshot``、``document``、``whiteboard``、``receipt``、``chat``、``other``。"""
    title: str
    note: str
    """用户写的说明。"""
    description: str
    """画面描述。"""
    ocr_text: str
    """图片里的文字。"""


def split_sessions[P: PhotoForPlanning](
    photos: Iterable[P], gap: timedelta = SESSION_GAP
) -> list[list[P]]:
    """按拍摄时间排序后切段：相邻两张相隔超过 ``gap`` 就切开。"""
    sessions: list[list[P]] = []
    for photo in sorted(photos, key=lambda p: (p.shot_at, p.record_id)):
        if sessions and photo.shot_at - sessions[-1][-1].shot_at <= gap:
            sessions[-1].append(photo)
        else:
            sessions.append([photo])
    return sessions


def make_batches[P: PhotoForPlanning](
    sessions: Sequence[Sequence[P]], max_photos: int
) -> list[list[list[P]]]:
    """把段按顺序装进批次，每批不超过 ``max_photos`` 张；单独一段太长时按时间硬切。"""
    if max_photos < 1:
        raise ValueError("max_photos 至少为 1")
    batches: list[list[list[P]]] = []
    current: list[list[P]] = []
    count = 0
    for session in sessions:
        for start in range(0, len(session), max_photos):
            piece = list(session[start : start + max_photos])
            if current and count + len(piece) > max_photos:
                batches.append(current)
                current, count = [], 0
            current.append(piece)
            count += len(piece)
    if current:
        batches.append(current)
    return batches


def select_loose[P: PhotoForPlanning](
    new: Sequence[P], loose: Iterable[P], window: timedelta
) -> list[P]:
    """零散照片里，离任一张新照片不超过 ``window`` 的那些（再给模型看一次）。"""
    shots = sorted(p.shot_at for p in new)
    if not shots:
        return []
    picked: list[P] = []
    for photo in loose:
        i = bisect_left(shots, photo.shot_at)
        nearest = [shots[j] for j in (i - 1, i) if 0 <= j < len(shots)]
        if any(abs(photo.shot_at - shot) <= window for shot in nearest):
            picked.append(photo)
    return picked


# ---------------------------------------------------------------------------
# 模型给的分组
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProposedAlbum:
    """模型给的一组：``album_id`` 不为空表示加进这个已有相册。"""

    album_id: AlbumId | None
    title: str
    summary: str
    photo_ids: tuple[RecordId, ...]


@dataclass(frozen=True)
class PlannedAlbum:
    """校验后的一组。新建时 ``title`` 一定不为空；加进已有相册时为空表示不改标题。"""

    album_id: AlbumId | None
    title: str
    summary: str
    photo_ids: tuple[RecordId, ...]


def validate_plan(
    proposals: Iterable[ProposedAlbum],
    *,
    shots: Mapping[RecordId, datetime],
    candidate_ids: Collection[AlbumId],
    zone: tzinfo,
) -> list[PlannedAlbum]:
    """校验模型给的分组（照片相册设计 §4.2 第 5 步）。

    - 照片 ID 必须在本批里（``shots`` 的键），每张只归一组（先被接受的那组）；
    - ``album_id`` 不为空时必须是候选相册；
    - 新相册至少 2 张、时间跨度不超过 14 天，不满足的整组丢弃；
    - 标题规范化，新相册的标题为空时用最早一张的日期。
    """
    used: set[RecordId] = set()
    planned: list[PlannedAlbum] = []
    for proposal in proposals:
        ids: list[RecordId] = []
        for record_id in proposal.photo_ids:
            if record_id in shots and record_id not in used and record_id not in ids:
                ids.append(record_id)
        if not ids:
            continue
        times = [shots[i] for i in ids]
        title = normalize_album_title(proposal.title)
        if proposal.album_id is not None:
            if proposal.album_id not in candidate_ids:
                continue
        else:
            if len(ids) < MIN_NEW_ALBUM_PHOTOS or max(times) - min(times) > MAX_NEW_ALBUM_SPAN:
                continue
            title = title or fallback_album_title(min(times), zone)
        used.update(ids)
        planned.append(
            PlannedAlbum(
                album_id=proposal.album_id,
                title=title,
                summary=_clean_summary(proposal.summary),
                photo_ids=tuple(ids),
            )
        )
    return planned


# ---------------------------------------------------------------------------
# 重复照片
# ---------------------------------------------------------------------------


def hamming(a: int, b: int) -> int:
    """两个 64 位哈希的汉明距离（库里存的是有符号 bigint，先按无符号处理）。"""
    return ((a ^ b) & _HASH_MASK).bit_count()


def _is_duplicate(photo: AlbumPhoto, earlier: AlbumPhoto) -> bool:
    if photo.file_id is not None and photo.file_id == earlier.file_id:
        return True
    if photo.dhash is None or earlier.dhash is None:
        return False
    return (
        abs(photo.shot_at - earlier.shot_at) <= DUPLICATE_MAX_INTERVAL
        and hamming(photo.dhash, earlier.dhash) <= DUPLICATE_MAX_DISTANCE
    )


def find_duplicates(photos: Iterable[AlbumPhoto]) -> dict[RecordId, RecordId | None]:
    """一个相册里每张照片是哪张的重复（None 表示不是重复）。

    按拍摄时间从早到晚看，和更早的某张「同一个文件」或「几乎一样且相差不超过 10 分钟」时，
    记为那张的重复；只和不是重复的照片比，所以都指向一组里最早的那张。
    """
    originals: list[AlbumPhoto] = []
    result: dict[RecordId, RecordId | None] = {}
    for photo in sorted(photos, key=lambda p: (p.shot_at, p.record_id)):
        match = next((o for o in originals if _is_duplicate(photo, o)), None)
        result[photo.record_id] = None if match is None else match.record_id
        if match is None:
            originals.append(photo)
    return result


@dataclass(frozen=True)
class PhotoStack:
    """相册里显示的一张照片，和折叠在它下面的重复照片。"""

    photo: AlbumPhoto
    duplicates: tuple[AlbumPhoto, ...] = ()


def stack_photos(members: Iterable[AlbumPhoto]) -> list[PhotoStack]:
    """按存好的 ``duplicate_of`` 折叠，按拍摄时间排序。

    指向的照片已经不在相册里（被删除或移出）时，这张单独显示。
    """
    ordered = sorted(members, key=lambda p: (p.shot_at, p.record_id))
    by_id = {p.record_id: p for p in ordered}

    def root(photo: AlbumPhoto) -> RecordId:
        seen = {photo.record_id}
        current = photo
        while current.duplicate_of is not None and current.duplicate_of in by_id:
            if current.duplicate_of in seen:  # 防御：数据里不该有环
                break
            seen.add(current.duplicate_of)
            current = by_id[current.duplicate_of]
        return current.record_id

    tops: list[AlbumPhoto] = []
    children: dict[RecordId, list[AlbumPhoto]] = {}
    for photo in ordered:
        top = root(photo)
        if top == photo.record_id:
            tops.append(photo)
        else:
            children.setdefault(top, []).append(photo)
    return [PhotoStack(t, tuple(children.get(t.record_id, ()))) for t in tops]
