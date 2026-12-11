"""相册的领域规则：切段、装批、选零散照片、校验分组、重复照片、相册和记录上的方法。"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cicada.records.app.extraction import format_image_content, parse_image_content
from cicada.records.app.ports import ImageReading
from cicada.records.domain.albums import (
    Album,
    AlbumPhoto,
    PhotoForPlanning,
    PhotoState,
    ProposedAlbum,
    find_duplicates,
    hamming,
    make_batches,
    select_loose,
    split_sessions,
    stack_photos,
    validate_plan,
)
from cicada.records.domain.errors import InvalidAlbumError, InvalidRecordError
from cicada.records.domain.model import AlbumRef, FileInfo, Record, RecordKind

T0 = datetime(2026, 12, 5, 2, 0, tzinfo=UTC)  # 北京时间 10:00
SHANGHAI = ZoneInfo("Asia/Shanghai")


def photo(record_id: int, minutes: float, state: PhotoState = PhotoState.NEW) -> PhotoForPlanning:
    return PhotoForPlanning(
        record_id=record_id,
        shot_at=T0 + timedelta(minutes=minutes),
        state=state,
        image_type="photo",
        title=f"照片 {record_id}",
        note="",
        description="",
        ocr_text="",
    )


def member(
    record_id: int,
    minutes: float,
    *,
    dhash: int | None = None,
    file_id: int | None = None,
    duplicate_of: int | None = None,
) -> AlbumPhoto:
    return AlbumPhoto(
        record_id=record_id,
        album_id=1,
        state=PhotoState.GROUPED,
        shot_at=T0 + timedelta(minutes=minutes),
        dhash=dhash,
        duplicate_of=duplicate_of,
        file_id=file_id if file_id is not None else 1000 + record_id,
    )


# -- 切段与装批 -----------------------------------------------------------------------


def test_split_sessions_cuts_at_gaps_longer_than_three_hours() -> None:
    photos = [photo(3, 200), photo(1, 0), photo(2, 170), photo(4, 600)]
    sessions = split_sessions(photos)
    assert [[p.record_id for p in s] for s in sessions] == [[1, 2, 3], [4]]


def test_make_batches_keeps_sessions_together_and_splits_long_ones() -> None:
    sessions = [[photo(i, i) for i in range(1, 4)], [photo(i, 600 + i) for i in range(4, 10)]]
    batches = make_batches(sessions, max_photos=4)
    assert [[[p.record_id for p in s] for s in batch] for batch in batches] == [
        [[1, 2, 3]],
        [[4, 5, 6, 7]],
        [[8, 9]],
    ]
    with pytest.raises(ValueError, match="max_photos"):
        make_batches(sessions, max_photos=0)


def test_select_loose_picks_only_photos_near_new_ones() -> None:
    new = [photo(1, 0), photo(2, 60 * 24 * 10)]
    loose = [
        photo(10, -60 * 24 * 2, PhotoState.LOOSE),  # 早两天：要
        photo(11, 60 * 24 * 5, PhotoState.LOOSE),  # 两张新照片中间、离哪张都超过 3 天：不要
        photo(12, 60 * 24 * 12, PhotoState.LOOSE),  # 晚于第二张两天：要
    ]
    picked = select_loose(new, loose, timedelta(days=3))
    assert [p.record_id for p in picked] == [10, 12]
    assert select_loose([], loose, timedelta(days=3)) == []


# -- 校验模型的分组 ---------------------------------------------------------------------


def test_validate_plan_rules() -> None:
    shots = {i: T0 + timedelta(hours=i) for i in range(1, 8)}
    shots[7] = T0 + timedelta(days=20)
    plan = validate_plan(
        [
            ProposedAlbum(
                None, "  杭州   出差 ", "开会和吃饭", (1, 2, 99, 2)
            ),  # 99 不在本批，2 重复
            ProposedAlbum(None, "单张", "", (3,)),  # 新相册只有 1 张：丢弃
            ProposedAlbum(None, "跨太久", "", (4, 7)),  # 跨了 20 天：丢弃
            ProposedAlbum(5, "", "补充摘要", (4,)),  # 加进候选相册
            ProposedAlbum(6, "不是候选", "", (5,)),  # 不是候选相册：丢弃
            ProposedAlbum(None, "", "", (1, 5, 6)),  # 1 已经归组；5、6 组成新相册，标题兜底
        ],
        shots=shots,
        candidate_ids={5},
        zone=SHANGHAI,
    )
    assert [(p.album_id, p.title, p.photo_ids) for p in plan] == [
        (None, "杭州 出差", (1, 2)),
        (5, "", (4,)),
        (None, "2026 年 12 月 5 日", (5, 6)),
    ]
    assert plan[1].summary == "补充摘要"


# -- 重复照片 -------------------------------------------------------------------------


def test_hamming_handles_signed_hashes() -> None:
    assert hamming(-1, -1) == 0
    assert hamming(-1, 0) == 64
    assert hamming(0b1011, 0b0001) == 2


def test_find_duplicates_same_file_or_near_identical_burst() -> None:
    photos = [
        member(1, 0, dhash=0b1111),
        member(2, 1, dhash=0b1110),  # 几乎一样、1 分钟后：1 的重复
        member(3, 60, dhash=0b1111),  # 几乎一样但隔了 1 小时：不是
        member(4, 2, dhash=0xFF00FF00),  # 差得远：不是
        member(5, 600, file_id=1001),  # 和 1 是同一个文件，不管时间：1 的重复
        member(6, 3, dhash=None),  # 没有哈希：不是
    ]
    assert find_duplicates(photos) == {1: None, 2: 1, 4: None, 6: None, 3: None, 5: 1}


def test_stack_photos_collapses_and_survives_missing_original() -> None:
    members = [
        member(1, 0),
        member(2, 1, duplicate_of=1),
        member(3, 2, duplicate_of=2),  # 链式也折叠到最早那张
        member(4, 5, duplicate_of=99),  # 指向的照片已不在相册：单独显示
        member(5, 9),
    ]
    stacks = stack_photos(members)
    assert [(s.photo.record_id, [d.record_id for d in s.duplicates]) for s in stacks] == [
        (1, [2, 3]),
        (4, []),
        (5, []),
    ]


# -- 相册 ---------------------------------------------------------------------------


def test_album_create_rename_absorb_and_span() -> None:
    album = Album.create(" 杭州出差 ", "  开会  ", [T0 + timedelta(hours=2), T0])
    assert (album.title, album.summary, album.started_at, album.ended_at) == (
        "杭州出差",
        "开会",
        T0,
        T0 + timedelta(hours=2),
    )
    album.absorb(title="杭州出差和西湖", summary="")
    assert (album.title, album.summary) == ("杭州出差和西湖", "开会")
    assert album.rename("  出差  ") is True
    assert album.title_by_user
    album.absorb(title="别的名字", summary="新摘要")
    assert (album.title, album.summary) == ("出差", "新摘要")
    album.fit_span([T0 + timedelta(days=1)])
    assert album.started_at == album.ended_at == T0 + timedelta(days=1)
    with pytest.raises(ValueError, match="ID"):
        album.ref()
    album.id = 7
    assert album.ref() == AlbumRef(7, "出差", "新摘要")


@pytest.mark.parametrize("title", ["", "   ", "长" * 31])
def test_album_rename_rejects_bad_titles(title: str) -> None:
    album = Album.create("相册", "", [T0])
    with pytest.raises(InvalidAlbumError):
        album.rename(title)


def test_album_create_requires_photos_and_title() -> None:
    with pytest.raises(InvalidAlbumError):
        Album.create("相册", "", [])
    with pytest.raises(InvalidAlbumError):
        Album.create("  ", "", [T0])


# -- 记录上的拍摄时间和相册 ---------------------------------------------------------------


def image_record(taken_at: datetime | None = None) -> Record:
    record = Record.capture_file(
        1, FileInfo("a.jpg", "image/jpeg", 10), caption="", captured_at=T0, taken_at=taken_at
    )
    record.id = 1
    return record


def test_taken_at_only_for_images_and_fill_only_when_empty() -> None:
    taken = T0 - timedelta(days=3)
    assert image_record(taken_at=taken).taken_at == taken
    pdf = Record.capture_file(
        2, FileInfo("a.pdf", "application/pdf", 10), caption="", captured_at=T0, taken_at=taken
    )
    assert pdf.taken_at is None
    assert pdf.fill_taken_at(taken) is False
    with pytest.raises(InvalidRecordError):
        image_record(taken_at=datetime(2026, 1, 1))

    record = image_record()
    assert record.fill_taken_at(taken) is True
    assert record.fill_taken_at(T0) is False
    assert record.taken_at == taken


def test_assign_album_updates_meta_and_search_labels() -> None:
    record = image_record()
    record.title = "白板"
    record.tags = ["工作"]
    assert record.search_labels() == "白板 工作"
    ref = AlbumRef(3, "杭州出差", "开会")
    assert record.assign_album(ref) is True
    assert record.assign_album(ref) is False
    assert record.album == ref
    assert record.meta["album"] == {"id": 3, "title": "杭州出差", "summary": "开会"}
    assert record.search_labels() == "白板 工作 杭州出差 开会"
    assert record.assign_album(None) is True
    assert "album" not in record.meta
    assert record.album is None


def test_album_ref_from_bad_meta() -> None:
    assert AlbumRef.from_meta(None) is None
    assert AlbumRef.from_meta({"id": "3", "title": "x"}) is None
    assert AlbumRef.from_meta({"id": 3, "title": "x", "summary": 1}) == AlbumRef(3, "x", "")


@pytest.mark.parametrize(
    ("ocr", "description"),
    [("发票 128 元", "一张发票"), ("", "海边"), ("只有文字", ""), ("", "")],
)
def test_parse_image_content_round_trip(ocr: str, description: str) -> None:
    content = format_image_content(ImageReading(ocr, description, "photo"))
    assert parse_image_content(content) == (ocr, description)


def test_record_kind_is_image_for_jpeg() -> None:
    assert image_record().kind is RecordKind.IMAGE
