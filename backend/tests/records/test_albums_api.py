"""相册：上传带拍摄时间 → 整理任务 → 相册接口、检索、缩略图（需要数据库）。"""

import io
from datetime import UTC, datetime, timedelta
from typing import Any

from PIL import Image, ImageDraw
from sqlalchemy import text

from cicada.platform.config import Settings
from cicada.platform.db import Database
from tests.records.support import RECORDS, RecordsHarness, records_app, records_settings

ALBUMS = "/api/v1/albums"
ORGANIZE_JOB = "records.organize_albums"
DAY1 = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
DAY8 = DAY1 + timedelta(days=7)


def scene(seed: int, size: tuple[int, int] = (320, 240)) -> Image.Image:
    image = Image.new("RGB", size, (240, 240, 240))
    draw = ImageDraw.Draw(image)
    width, height = size
    for i in range(6):
        x = (seed * 37 + i * 53) % width
        y = (seed * 19 + i * 41) % height
        shade = (seed * 29 + i * 67) % 200
        draw.rectangle([x, y, x + width // 4, y + height // 4], fill=(shade, shade, shade))
    return image


def jpeg(image: Image.Image, exif: Image.Exif | None = None) -> bytes:
    out = io.BytesIO()
    if exif is None:
        image.save(out, format="JPEG", quality=90)
    else:
        image.save(out, format="JPEG", quality=90, exif=exif.tobytes())
    return out.getvalue()


def data_of(response: Any, status: int = 200, code: str = "OK") -> Any:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["code"] == code, body
    return body["data"]


async def upload_photo(
    h: RecordsHarness, name: str, data: bytes, taken_at: datetime | None, caption: str = ""
) -> str:
    form = {"caption": caption}
    if taken_at is not None:
        form["takenAt"] = taken_at.isoformat()
    response = await h.client.post(
        f"{RECORDS}/files", files={"file": (name, data, "image/jpeg")}, data=form
    )
    record: dict[str, Any] = data_of(response, 201)
    return str(record["id"])


async def organize(h: RecordsHarness, plan: dict[str, Any] | None = None) -> None:
    """入队整理任务并执行；``plan`` 是模型这次要给的分组。"""
    data_of(await h.client.post(f"{ALBUMS}/organize"), 202)
    if plan is not None:
        h.chat.script([plan])
    assert await h.run_jobs((ORGANIZE_JOB,)) == []


async def album_events(database: Database) -> list[str]:
    async with database.transaction() as session:
        rows = await session.execute(
            text("SELECT type FROM events WHERE subject_type = 'album' ORDER BY id")
        )
        return [str(r.type) for r in rows]


async def seed_trip(h: RecordsHarness) -> list[str]:
    """第 1 天的三张（前两张是连拍）和第 8 天的一张，加工完成。"""
    burst = scene(1)
    ids = [
        await upload_photo(h, "a.jpg", jpeg(burst), DAY1, caption="会议白板"),
        await upload_photo(h, "b.jpg", jpeg(burst.resize((300, 225))), DAY1 + timedelta(minutes=1)),
        await upload_photo(h, "c.jpg", jpeg(scene(5)), DAY1 + timedelta(minutes=30)),
        await upload_photo(h, "d.jpg", jpeg(scene(9)), DAY8),
    ]
    assert await h.run_jobs() == []
    return ids


async def test_organize_creates_album_collapses_burst_and_is_searchable(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        one, two, three, four = await seed_trip(h)

        first = data_of(await h.client.post(f"{ALBUMS}/organize"), 202)
        again = data_of(await h.client.post(f"{ALBUMS}/organize"), 202)
        assert (first, again) == ({"queued": True}, {"queued": False})
        assert data_of(await h.client.get(ALBUMS))["organizing"] is True

        h.chat.script(
            [
                {
                    "albums": [
                        {
                            "album_id": None,
                            "title": "杭州出差",
                            "summary": "周会白板和合影",
                            "photo_ids": [int(one), int(two), int(three)],
                        }
                    ]
                }
            ]
        )
        assert await h.run_jobs((ORGANIZE_JOB,)) == []

        page = data_of(await h.client.get(ALBUMS))
        assert page["organizing"] is False
        assert page["total"] == 1
        [album] = page["items"]
        assert album["title"] == "杭州出差"
        assert album["photoCount"] == 2
        assert album["coverRecordId"] == one
        assert album["startedAt"] == "2026-12-01T02:00:00Z"
        assert album["endedAt"] == "2026-12-01T02:30:00Z"

        detail = data_of(await h.client.get(f"{ALBUMS}/{album['id']}"))
        assert [(p["recordId"], p["duplicates"]) for p in detail["photos"]] == [
            (one, [two]),
            (three, []),
        ]
        assert detail["titleByUser"] is False

        record = await h.get(one)
        assert record["album"] == {"id": album["id"], "title": "杭州出差"}
        assert record["takenAt"] == "2026-12-01T02:00:00Z"
        assert (await h.get(four))["album"] is None

        found = data_of(await h.client.get(RECORDS, params={"q": "杭州出差"}))
        assert {item["id"] for item in found["items"]} >= {one, two, three}

        # 模型看到的是四张照片，第 8 天那张单独成段
        request = h.chat.calls[-1].request
        prompt = request.messages[-1].content
        assert isinstance(prompt, str)
        assert f"#{one} 2026-12-01 10:00" in prompt
        assert f"\n\n#{four} 2026-12-08 10:00" in prompt
        assert "说明：会议白板" in prompt

        assert await album_events(database) == ["records.album.created"]
        async with database.transaction() as session:
            rows = await session.execute(text("SELECT record_id, state FROM album_photos"))
            states = {int(r.record_id): str(r.state) for r in rows}
        assert states == {
            int(one): "grouped",
            int(two): "grouped",
            int(three): "grouped",
            int(four): "loose",
        }


async def test_rename_remove_and_dissolve(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        one, two, three, four = await seed_trip(h)
        await organize(
            h,
            {
                "albums": [
                    {"title": "出差", "summary": "", "photo_ids": [int(one), int(two), int(three)]}
                ]
            },
        )
        [album] = data_of(await h.client.get(ALBUMS))["items"]
        url = f"{ALBUMS}/{album['id']}"

        bad = await h.client.patch(url, json={"title": "  "})
        data_of(bad, 400, "INVALID_ARGUMENT")
        renamed = data_of(await h.client.patch(url, json={"title": "杭州 出差"}))
        assert (renamed["title"], renamed["titleByUser"]) == ("杭州 出差", True)
        assert (await h.get(three))["album"]["title"] == "杭州 出差"

        removed = data_of(await h.client.delete(f"{url}/photos/{one}"))
        assert removed == {"removed": [one, two], "albumDeleted": False}
        assert (await h.get(one))["album"] is None
        data_of(await h.client.delete(f"{url}/photos/{four}"), 404, "ALBUM_PHOTO_NOT_FOUND")

        # 再上传一张同一天的照片；模型想把它和移出过的照片加进相册、顺便改名
        five = await upload_photo(h, "e.jpg", jpeg(scene(12)), DAY1 + timedelta(hours=1))
        assert await h.run_jobs() == []
        await organize(
            h,
            {
                "albums": [
                    {
                        "album_id": int(album["id"]),
                        "title": "模型起的新名字",
                        "summary": "补充了一张",
                        "photo_ids": [int(five), int(one)],
                    }
                ]
            },
        )
        detail = data_of(await h.client.get(url))
        assert detail["title"] == "杭州 出差"  # 改过名的不再被改
        assert detail["summary"] == "补充了一张"
        assert [p["recordId"] for p in detail["photos"]] == [three, five]
        assert (await h.get(one))["album"] is None  # 移出过的不会被加回来

        dissolved = data_of(await h.client.delete(url))
        assert dissolved == {"id": album["id"], "photos": 2}
        data_of(await h.client.get(url), 404, "ALBUM_NOT_FOUND")
        assert (await h.get(five))["album"] is None
        assert data_of(await h.client.get(ALBUMS))["total"] == 0
        assert await album_events(database) == [
            "records.album.created",
            "records.album.renamed",
            "records.album.photos_removed",
            "records.album.extended",
            "records.album.dissolved",
        ]


async def test_deleted_photos_leave_empty_album_which_is_removed(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        one, two, three, _ = await seed_trip(h)
        await organize(
            h, {"albums": [{"title": "出差", "photo_ids": [int(one), int(two), int(three)]}]}
        )
        for record_id in (one, two, three):
            data_of(await h.client.delete(f"{RECORDS}/{record_id}"))
        assert data_of(await h.client.get(ALBUMS))["total"] == 0
        await organize(h)
        async with database.transaction() as session:
            count = (await session.execute(text("SELECT count(*) FROM albums"))).scalar_one()
        assert count == 0


async def test_taken_at_from_form_or_exif(settings: Settings) -> None:
    async with records_app(settings) as h:
        future = datetime.now(UTC) + timedelta(days=2)
        ignored = await upload_photo(h, "f.jpg", jpeg(scene(20)), future)
        assert (await h.get(ignored))["takenAt"] is None

        bad = await h.client.post(
            f"{RECORDS}/files",
            files={"file": ("g.jpg", jpeg(scene(21)), "image/jpeg")},
            data={"takenAt": "2026-12-01 10:00"},
        )
        data_of(bad, 400, "INVALID_ARGUMENT")

        exif = Image.Exif()
        exif[0x8769] = {0x9003: "2026:11:20 09:30:00", 0x9011: "+08:00"}
        from_exif = await upload_photo(h, "h.jpg", jpeg(scene(22), exif), None)
        assert (await h.get(from_exif))["takenAt"] is None
        assert await h.run_jobs() == []
        await organize(h)  # 登记时从原文件补上拍摄时间
        assert (await h.get(from_exif))["takenAt"] == "2026-11-20T01:30:00Z"


async def test_thumbnail(settings: Settings) -> None:
    async with records_app(settings) as h:
        photo = await upload_photo(h, "big.jpg", jpeg(scene(3, (1600, 1200))), None)
        response = await h.client.get(f"{RECORDS}/{photo}/thumbnail")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "private, max-age=604800"
        assert response.headers["x-content-type-options"] == "nosniff"
        with Image.open(io.BytesIO(response.content)) as thumb:
            assert max(thumb.size) == 480
        again = await h.client.get(f"{RECORDS}/{photo}/thumbnail")
        assert again.content == response.content

        note = await h.create("一段文字")
        data_of(
            await h.client.get(f"{RECORDS}/{note['id']}/thumbnail"), 404, "THUMBNAIL_UNAVAILABLE"
        )
        data_of(await h.client.get(f"{RECORDS}/999/thumbnail"), 404, "RECORD_NOT_FOUND")


async def test_one_run_keeps_organizing_until_all_photos_registered(
    settings: Settings, database: Database
) -> None:
    """补传几千张历史照片时，一次整理任务连续整理多轮，不用等好几个晚上。"""
    config = records_settings(albums_max_photos_per_run=2, albums_max_rounds_per_run=3)
    async with records_app(settings, records=config) as h:
        for i in range(7):
            await upload_photo(h, f"p{i}.jpg", jpeg(scene(40 + i)), DAY1 + timedelta(minutes=i))
        assert await h.run_jobs() == []
        await organize(h)
        async with database.transaction() as session:
            registered = (await session.execute(text("SELECT count(*) FROM album_photos"))).scalar()
        assert registered == 6  # 3 轮 × 每轮 2 张，剩下的留给下一次
        await organize(h)
        async with database.transaction() as session:
            registered = (await session.execute(text("SELECT count(*) FROM album_photos"))).scalar()
        assert registered == 7


async def test_heic_original_upload_and_preview(settings: Settings) -> None:
    exif = Image.Exif()
    exif[0x8769] = {0x9003: "2026:11:20 09:30:00", 0x9011: "+08:00"}
    out = io.BytesIO()
    scene(5, (3000, 2000)).save(out, format="HEIF", exif=exif.tobytes())
    async with records_app(settings) as h:
        response = await h.client.post(
            f"{RECORDS}/files", files={"file": ("IMG_0001.HEIC", out.getvalue(), "image/heic")}
        )
        record = data_of(response, 201)
        assert record["kind"] == "image"
        photo = str(record["id"])

        original = await h.client.get(f"{RECORDS}/{photo}/file")
        assert original.status_code == 200
        assert original.headers["content-type"] == "image/heic"
        assert original.headers["content-disposition"].startswith("inline")

        preview = await h.client.get(f"{RECORDS}/{photo}/preview")
        assert preview.status_code == 200
        assert preview.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(preview.content)) as image:
            assert image.format == "JPEG"
            assert max(image.size) == 2048
        thumb = await h.client.get(f"{RECORDS}/{photo}/thumbnail")
        assert thumb.status_code == 200

        assert await h.run_jobs() == []
        await organize(h)  # 整理时从 HEIC 的 EXIF 补上拍摄时间
        assert (await h.get(photo))["takenAt"] == "2026-11-20T01:30:00Z"

        note = await h.create("一段文字")
        data_of(await h.client.get(f"{RECORDS}/{note['id']}/preview"), 404, "THUMBNAIL_UNAVAILABLE")


async def test_unparseable_plan_marks_batch_loose_instead_of_failing(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        await seed_trip(h)
        data_of(await h.client.post(f"{ALBUMS}/organize"), 202)
        h.chat.script(["不是 JSON", "还是不是 JSON"])  # 结构化输出两次都不合格
        assert await h.run_jobs((ORGANIZE_JOB,)) == []
        async with database.transaction() as session:
            states = {
                str(r.state) for r in await session.execute(text("SELECT state FROM album_photos"))
            }
        assert states == {"loose"}
        assert data_of(await h.client.get(ALBUMS))["total"] == 0
