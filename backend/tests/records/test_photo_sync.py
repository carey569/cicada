"""iPhone 相册同步接口：查询、上传原图、重复和删除后的处理、库列表默认不显示（需要数据库）。"""

import io
from datetime import datetime
from typing import Any
from urllib.parse import quote

import pytest
from PIL import Image
from sqlalchemy import text

from cicada.platform.config import Settings
from tests.records.support import RECORDS, RecordsHarness, make_pdf, records_app

SYNC = "/api/v1/photo-sync"
KEY_A = "0123456789abcdef0123456789abcdef"
KEY_B = "fedcba9876543210fedcba9876543210"
KEY_C = "00000000000000000000000000000000"
pytestmark = pytest.mark.usefixtures("database")  # 每个用例从空库开始


def heic(color: tuple[int, int, int] = (30, 140, 90)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(out, format="HEIF")
    return out.getvalue()


def data_of(response: Any, status: int = 200, code: str = "OK") -> Any:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["code"] == code, body
    return body["data"]


async def put_asset(
    h: RecordsHarness, key: str, data: bytes, headers: dict[str, str] | None = None
) -> Any:
    return await h.client.put(
        f"{SYNC}/assets/{key}",
        content=data,
        headers={"Content-Type": "image/heic", **(headers or {})},
    )


async def lookup(h: RecordsHarness, keys: list[str]) -> list[str]:
    known: list[str] = data_of(await h.client.post(f"{SYNC}/lookup", json={"keys": keys}))["known"]
    return known


async def job_of(h: RecordsHarness, record_id: str) -> tuple[int, datetime, datetime]:
    async with h.runtime.database.transaction() as session:
        row = (
            await session.execute(
                text(
                    "SELECT priority, run_after, created_at FROM jobs "
                    "WHERE type = 'records.process' AND payload->>'record_id' = :id"
                ),
                {"id": record_id},
            )
        ).one()
    return int(row.priority), row.run_after, row.created_at


async def test_upload_original_then_repeat_and_lookup(settings: Settings) -> None:
    async with records_app(settings) as h:
        assert await lookup(h, []) == []
        assert await lookup(h, [KEY_A, KEY_B]) == []

        name = quote("IMG_0001 我的.HEIC")
        created = data_of(
            await put_asset(
                h,
                KEY_A,
                heic(),
                {"X-Cicada-Taken-At": "2026-11-20T09:30:00+08:00", "X-Cicada-File-Name": name},
            ),
            201,
        )
        assert created["status"] == "created"
        record_id = created["recordId"]
        record = await h.get(record_id)
        assert record["kind"] == "image"
        assert record["origin"] == "photo_sync"
        assert record["takenAt"] == "2026-11-20T01:30:00Z"
        assert record["capturedAt"] == "2026-11-20T01:30:00Z"  # 记下时间取拍摄时间
        assert record["file"]["name"] == "IMG_0001 我的.HEIC"
        assert record["file"]["mime"] == "image/heic"
        priority, run_after, created_at = await job_of(h, record_id)
        assert priority == -10
        assert run_after <= created_at  # 新照片马上加工

        again = data_of(await put_asset(h, KEY_A, heic()))
        assert again == {"status": "exists", "recordId": record_id}
        # 换了 key（比如换了手机），内容相同：也算已存在，不新建记录
        same_bytes = data_of(await put_asset(h, KEY_B, heic()))
        assert same_bytes == {"status": "exists", "recordId": record_id}
        assert await lookup(h, [KEY_B, KEY_A, KEY_A]) == [KEY_A]


async def test_deleted_photo_is_never_synced_again(settings: Settings) -> None:
    async with records_app(settings) as h:
        record_id = data_of(await put_asset(h, KEY_A, heic()), 201)["recordId"]
        data_of(await h.client.delete(f"{RECORDS}/{record_id}"))
        assert data_of(await put_asset(h, KEY_A, heic())) == {
            "status": "skipped",
            "recordId": record_id,
        }
        assert data_of(await put_asset(h, KEY_B, heic())) == {
            "status": "skipped",
            "recordId": record_id,
        }
        assert await lookup(h, [KEY_A]) == [KEY_A]


async def test_backfill_is_processed_last(settings: Settings) -> None:
    async with records_app(settings) as h:
        record_id = data_of(
            await put_asset(h, KEY_C, heic((200, 30, 30)), {"X-Cicada-Backfill": "1"}), 201
        )["recordId"]
        priority, run_after, created_at = await job_of(h, record_id)
        assert priority == -20
        info = h.llm.chat("vision").info
        expected = h.llm.prices.next_off_peak(info.provider, info.model, created_at)
        assert abs((run_after - expected).total_seconds()) < 5


async def test_synced_photos_hidden_from_default_list(settings: Settings) -> None:
    async with records_app(settings) as h:
        note = await h.create("今天的想法")
        photo = data_of(await put_asset(h, KEY_A, heic()), 201)["recordId"]
        default = data_of(await h.client.get(RECORDS))
        assert [item["id"] for item in default["items"]] == [note["id"]]
        images = data_of(await h.client.get(RECORDS, params={"kind": "image"}))
        assert [item["id"] for item in images["items"]] == [photo]


async def test_rejects_bad_input(settings: Settings) -> None:
    async with records_app(settings) as h:
        data_of(await put_asset(h, KEY_A, make_pdf(["hello"])), 415, "UNSUPPORTED_MEDIA_TYPE")
        data_of(
            await put_asset(h, KEY_A, heic(), {"X-Cicada-Taken-At": "yesterday"}),
            400,
            "INVALID_ARGUMENT",
        )
        data_of(await put_asset(h, KEY_A.upper(), heic()), 400, "INVALID_ARGUMENT")
        data_of(
            await h.client.post(f"{SYNC}/lookup", json={"keys": ["not-a-key"]}),
            400,
            "INVALID_ARGUMENT",
        )
        data_of(
            await h.client.post(f"{SYNC}/lookup", json={"keys": [KEY_A] * 501}),
            400,
            "INVALID_ARGUMENT",
        )
        assert await lookup(h, [KEY_A]) == []
