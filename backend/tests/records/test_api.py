"""记录接口：统一响应体、camelCase、错误码、幂等、上传大小和类型、下载头、列表、修改、删除、采纳建议。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.records.adapters.files import StorageFileStore
from cicada.records.app.ports import WebFile
from tests.records.support import (
    RECORDS,
    enrichment,
    intent,
    make_audio,
    make_jpeg,
    make_pdf,
    records_app,
    records_settings,
    tomorrow_nine_beijing,
)

KEY = "6b1f0c1e-8f5a-4a0e-9b7d-1d0c2f3e4a5b"
OTHER_KEY = "7c2f0c1e-8f5a-4a0e-9b7d-1d0c2f3e4a5b"


def envelope(response: httpx.Response, status: int, code: str = "OK") -> Any:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"code", "message", "data", "requestId"}
    assert body["code"] == code
    assert body["requestId"]
    return body["data"]


# -- 新建 ---------------------------------------------------------------------------


async def test_create_text_record_response_shape(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        moment = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=0)
        captured = moment.isoformat()
        data = envelope(
            await h.client.post(RECORDS, json={"text": "记一笔", "capturedAt": captured}), 201
        )
        assert set(data) == {
            "id",
            "kind",
            "origin",
            "rawText",
            "note",
            "sourceUrl",
            "file",
            "title",
            "summary",
            "tags",
            "status",
            "warnings",
            "error",
            "retryable",
            "reminders",
            "reminderSuggestions",
            "capturedAt",
            "createdAt",
            "processedAt",
            "takenAt",
            "album",
        }
        assert data["takenAt"] is None
        assert data["album"] is None
        assert isinstance(data["id"], str)
        assert data["status"] == "pending"
        assert data["origin"] == "capture"
        assert data["capturedAt"] == moment.isoformat().replace("+00:00", "Z")
        assert await h.event_types(data["id"]) == ["records.record.created"]
        async with database.transaction() as session:
            job = (await session.execute(text("SELECT type, payload FROM jobs"))).one()
        assert job.type == "records.process"
        assert job.payload == {"record_id": data["id"]}


async def test_create_validation_errors(settings: Settings, database: Database) -> None:
    async with records_app(settings, records=records_settings(max_text_chars=10)) as h:
        envelope(await h.client.post(RECORDS, json={"text": "   "}), 400, "INVALID_ARGUMENT")
        envelope(await h.client.post(RECORDS, json={"text": "x" * 11}), 400, "INVALID_ARGUMENT")
        envelope(await h.client.post(RECORDS, json={}), 400, "INVALID_ARGUMENT")
        naive = {"text": "x", "capturedAt": "2026-12-07T10:00:00"}
        envelope(await h.client.post(RECORDS, json=naive), 400, "INVALID_ARGUMENT")
        bad_key = await h.client.post(RECORDS, json={"text": "x"}, headers={"Idempotency-Key": "1"})
        envelope(bad_key, 400, "INVALID_ARGUMENT")


async def test_future_captured_at_is_clamped(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        future = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        data = envelope(await h.client.post(RECORDS, json={"text": "x", "capturedAt": future}), 201)
        captured = datetime.fromisoformat(data["capturedAt"])
        assert captured < datetime.now(UTC) + timedelta(minutes=1)
        past = (datetime.now(UTC) - timedelta(days=2)).isoformat()
        offline = envelope(
            await h.client.post(RECORDS, json={"text": "y", "capturedAt": past}), 201
        )
        assert datetime.fromisoformat(offline["capturedAt"]) < datetime.now(UTC) - timedelta(days=1)


async def test_idempotency_key_replay_and_conflict(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        headers = {"Idempotency-Key": KEY}
        first = await h.client.post(RECORDS, json={"text": "同一条"}, headers=headers)
        created = envelope(first, 201)
        assert "Idempotent-Replayed" not in first.headers
        again = await h.client.post(RECORDS, json={"text": "同一条"}, headers=headers)
        assert envelope(again, 200)["id"] == created["id"]
        assert again.headers["Idempotent-Replayed"] == "true"
        upper = {"Idempotency-Key": KEY.upper()}
        replay = await h.client.post(RECORDS, json={"text": "同一条"}, headers=upper)
        assert envelope(replay, 200)["id"] == created["id"]
        conflict = await h.client.post(RECORDS, json={"text": "不同内容"}, headers=headers)
        envelope(conflict, 409, "CONFLICT")
        upload = await h.client.post(
            f"{RECORDS}/files",
            files={"file": ("a.jpg", make_jpeg(), "image/jpeg")},
            headers=headers,
        )
        envelope(upload, 409, "CONFLICT")
        async with database.transaction() as session:
            count = (await session.execute(text("SELECT count(*) FROM records"))).scalar_one()
        assert count == 1


async def test_concurrent_requests_with_same_key_create_one_record(
    settings: Settings, database: Database
) -> None:
    import asyncio

    async with records_app(settings) as h:
        headers = {"Idempotency-Key": OTHER_KEY}
        responses = await asyncio.gather(
            *(h.client.post(RECORDS, json={"text": "并发"}, headers=headers) for _ in range(4))
        )
        ids = {envelope(r, r.status_code)["id"] for r in responses}
        assert len(ids) == 1
        assert sorted(r.status_code for r in responses).count(201) == 1


# -- 上传 ---------------------------------------------------------------------------


async def test_upload_file_and_download_with_safe_headers(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        image = make_jpeg()
        body = await h.upload("../../照片.JPG", image, "text/html", caption="  白板  ")
        data = body["data"]
        assert data["kind"] == "image"
        assert data["rawText"] == "白板"
        assert data["file"] == {
            "name": "照片.JPG",
            "mime": "image/jpeg",
            "size": len(image),
            "url": f"/api/v1/records/{data['id']}/file",
        }
        response = await h.client.get(f"{RECORDS}/{data['id']}/file")
        assert response.status_code == 200
        assert response.content == image
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["content-disposition"].startswith("inline;")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
        text_record = await h.create("没有文件")
        envelope(
            await h.client.get(f"{RECORDS}/{text_record['id']}/file"), 404, "RECORD_FILE_MISSING"
        )
        envelope(await h.client.get(f"{RECORDS}/999/file"), 404, "RECORD_NOT_FOUND")


async def test_upload_text_file_is_downloaded_as_attachment(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        data = (await h.upload("清单.txt", "牛奶\n面包".encode(), "text/plain"))["data"]
        assert data["file"]["mime"] == "text/plain"
        response = await h.client.get(f"{RECORDS}/{data['id']}/file")
        assert response.headers["content-type"] == "text/plain; charset=utf-8"
        assert response.headers["content-disposition"].startswith("attachment;")


async def test_upload_size_limits(settings: Settings, database: Database) -> None:
    async with records_app(settings, records=records_settings(max_file_mb=1)) as h:
        # Content-Length 一看就超：不读请求体直接 413
        huge = b"\xff\xd8\xff" + b"0" * (3 * 1024 * 1024)
        envelope(
            await h.client.post(f"{RECORDS}/files", files={"file": ("a.jpg", huge, "image/jpeg")}),
            413,
            "FILE_TOO_LARGE",
        )
        # 略超：边收边数，超过 1 MB 中止
        big = make_jpeg() + b"0" * (1024 * 1024 + 10)
        envelope(
            await h.client.post(f"{RECORDS}/files", files={"file": ("a.jpg", big, "image/jpeg")}),
            413,
            "FILE_TOO_LARGE",
        )
        async with database.transaction() as session:
            assert (await session.execute(text("SELECT count(*) FROM records"))).scalar_one() == 0


async def test_upload_type_whitelist(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        cases = [
            ("page.html", b"<!DOCTYPE html><script>alert(1)</script>", "text/html"),
            ("x.svg", b"<svg onload=alert(1)>", "image/svg+xml"),
            ("a.zip", b"PK\x03\x04" + b"\x00" * 100, "application/zip"),
            ("empty.txt", b"", "text/plain"),
            ("bin.dat", b"\x00\x01\x02\x03" * 10, "application/octet-stream"),
        ]
        for name, data, mime in cases:
            response = await h.client.post(f"{RECORDS}/files", files={"file": (name, data, mime)})
            envelope(response, 415, "UNSUPPORTED_MEDIA_TYPE")


async def test_upload_request_errors(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        envelope(await h.client.post(f"{RECORDS}/files", json={"x": 1}), 400, "INVALID_ARGUMENT")
        no_file = await h.client.post(
            f"{RECORDS}/files", data={"caption": "x"}, files={"other": ("a", b"x")}
        )
        envelope(no_file, 400, "INVALID_ARGUMENT")
        bad_time = await h.client.post(
            f"{RECORDS}/files",
            files={"file": ("a.jpg", make_jpeg(), "image/jpeg")},
            data={"capturedAt": "昨天"},
        )
        envelope(bad_time, 400, "INVALID_ARGUMENT")


async def test_duplicate_upload_window_and_idempotent_upload(
    settings: Settings, database: Database, tmp_path: Path
) -> None:
    audio = await make_audio(tmp_path / "a.webm")
    async with records_app(settings) as h:
        first = (await h.upload("a.webm", audio, "audio/webm"))["data"]
        again = await h.client.post(
            f"{RECORDS}/files", files={"file": ("a.webm", audio, "audio/webm")}
        )
        assert envelope(again, 200)["id"] == first["id"]
        assert again.headers["Idempotent-Replayed"] == "true"
        headers = {"Idempotency-Key": KEY}
        keyed = await h.upload("b.jpg", make_jpeg(), "image/jpeg", headers=headers)
        replay = await h.client.post(
            f"{RECORDS}/files",
            files={"file": ("b.jpg", make_jpeg(), "image/jpeg")},
            headers=headers,
        )
        assert envelope(replay, 200)["id"] == keyed["data"]["id"]
    async with records_app(
        settings, records=records_settings(duplicate_upload_window_minutes=0)
    ) as h:
        later = (await h.upload("a.webm", audio, "audio/webm"))["data"]
        assert later["id"] != first["id"]
        async with database.transaction() as session:
            meta = (
                await session.execute(
                    text("SELECT meta, file_id FROM records WHERE id = :id"),
                    {"id": int(later["id"])},
                )
            ).one()
            files = (await session.execute(text("SELECT count(*) FROM files"))).scalar_one()
        assert meta.meta["duplicate_of"] == int(first["id"])
        assert files == 2  # 同一文件只存一份（另一份是图片）


async def test_link_pdf_is_downloadable(settings: Settings, database: Database) -> None:
    url = "https://example.com/paper.pdf"
    pdf = make_pdf(["A linked paper about retrieval fusion and ranking"])
    async with records_app(settings) as h:
        stored = await StorageFileStore(h.runtime.files).save_fetched(
            pdf, filename="paper.pdf", mime="application/pdf"
        )
        h.fetcher.results[url] = WebFile(final_url=url, file=stored, data=pdf)
        created = await h.create(url)
        h.chat.script([enrichment("论文")])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["file"]["name"] == "paper.pdf"
        assert record["extras"]["web"]["fileId"] == stored.file_id
        assert "linked paper" in record["content"]
        response = await h.client.get(f"{RECORDS}/{created['id']}/file")
        assert response.content == pdf
        assert response.headers["content-disposition"].startswith("attachment;")
        async with database.transaction() as session:
            status = (
                await session.execute(
                    text("SELECT status FROM files WHERE id = :id"), {"id": stored.file_id}
                )
            ).scalar_one()
        assert status == "attached"


# -- 读取 ---------------------------------------------------------------------------


async def test_list_filters_pagination_and_order(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        base = datetime.now(UTC) - timedelta(days=10)
        ids = []
        for i in range(5):
            captured = (base + timedelta(days=i)).isoformat()
            data = envelope(
                await h.client.post(RECORDS, json={"text": f"第{i}条", "capturedAt": captured}), 201
            )
            ids.append(data["id"])
        link = await h.create("https://example.com/a")
        data = envelope(await h.client.get(RECORDS, params={"pageSize": 2}), 200)
        assert data["total"] == 6
        assert [i["id"] for i in data["items"]] == [link["id"], ids[4]]
        assert "match" not in data["items"][0]
        assert "degraded" not in data
        data = envelope(await h.client.get(RECORDS, params={"pageSize": 2, "page": 3}), 200)
        assert [i["id"] for i in data["items"]] == [ids[1], ids[0]]
        data = envelope(await h.client.get(RECORDS, params={"kind": "link"}), 200)
        assert [i["id"] for i in data["items"]] == [link["id"]]
        since = (base + timedelta(days=2, hours=1)).isoformat()
        until = (base + timedelta(days=4)).isoformat()
        data = envelope(await h.client.get(RECORDS, params={"since": since, "until": until}), 200)
        assert [i["id"] for i in data["items"]] == [ids[3]]
        data = envelope(await h.client.get(RECORDS, params={"status": "pending"}), 200)
        assert data["total"] == 6
        h.chat.script([enrichment("x", tags=["标签A"])])
        assert await h.run_jobs() == []
        data = envelope(await h.client.get(RECORDS, params={"status": ["ready"]}), 200)
        assert data["total"] == 6
        data = envelope(await h.client.get(RECORDS, params={"tag": "#标签a"}), 200)
        assert data["total"] == 1
        envelope(await h.client.get(RECORDS, params={"kind": "video"}), 400, "INVALID_ARGUMENT")
        envelope(await h.client.get(RECORDS, params={"pageSize": 101}), 400, "INVALID_ARGUMENT")
        naive = {"since": "2026-12-01T00:00:00"}
        envelope(await h.client.get(RECORDS, params=naive), 400, "INVALID_ARGUMENT")


async def test_detail_content_paging_aligns_to_newline(
    settings: Settings, database: Database
) -> None:
    lines = "\n".join(f"第{i:03d}行内容" for i in range(100))
    async with records_app(settings) as h:
        created = await h.create(lines)
        assert await h.run_jobs() == []
        first = envelope(
            await h.client.get(f"{RECORDS}/{created['id']}", params={"contentLimit": 25}), 200
        )
        assert first["content"].endswith("\n")
        assert first["contentOffset"] == 0
        assert first["contentTotalChars"] == len(lines)
        offset = first["contentNextOffset"]
        assert offset == len(first["content"])
        rest = envelope(
            await h.client.get(
                f"{RECORDS}/{created['id']}",
                params={"contentOffset": offset, "contentLimit": 50000},
            ),
            200,
        )
        assert first["content"] + rest["content"] == lines
        assert rest["contentNextOffset"] is None
        assert rest["extras"] == {}
        envelope(
            await h.client.get(f"{RECORDS}/{created['id']}", params={"contentLimit": 0}),
            400,
            "INVALID_ARGUMENT",
        )
        envelope(await h.client.get(f"{RECORDS}/abc"), 400, "INVALID_ARGUMENT")
        envelope(await h.client.get(f"{RECORDS}/12345"), 404, "RECORD_NOT_FOUND")


# -- 修改、重试、删除 -----------------------------------------------------------------------


async def test_patch_title_and_tags(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        created = await h.create("原文")
        h.chat.script([enrichment("模型标题", tags=["a"])])
        assert await h.run_jobs() == []
        url = f"{RECORDS}/{created['id']}"
        data = envelope(
            await h.client.patch(url, json={"title": " 新标题 ", "tags": ["#B", "b", "c"]}), 200
        )
        assert data["title"] == "新标题"
        assert data["tags"] == ["b", "c"]
        assert data["rawText"] == "原文"
        envelope(
            await h.client.patch(url, json={"rawText": "改原文"}), 409, "RECORD_CONTENT_IMMUTABLE"
        )
        envelope(
            await h.client.patch(url, json={"title": "t", "sourceUrl": None}),
            409,
            "RECORD_CONTENT_IMMUTABLE",
        )
        envelope(await h.client.patch(url, json={}), 400, "INVALID_ARGUMENT")
        envelope(await h.client.patch(url, json={"title": "  "}), 400, "INVALID_ARGUMENT")
        envelope(
            await h.client.patch(url, json={"tags": [str(i) for i in range(11)]}),
            400,
            "INVALID_ARGUMENT",
        )
        envelope(
            await h.client.patch(f"{RECORDS}/999", json={"title": "x"}), 404, "RECORD_NOT_FOUND"
        )
        async with database.transaction() as session:
            event = (
                await session.execute(
                    text("SELECT data FROM events WHERE type = 'records.record.updated'")
                )
            ).scalar_one()
        assert event == {"fields": ["title", "tags"], "tagsBefore": ["a"], "tagsAfter": ["b", "c"]}


async def test_retry_rules(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        created = await h.create("还没处理")
        url = f"{RECORDS}/{created['id']}/retry"
        envelope(await h.client.post(url), 409, "RECORD_NOT_RETRYABLE")
        assert await h.run_jobs() == []
        envelope(await h.client.post(url), 409, "RECORD_NOT_RETRYABLE")
        envelope(await h.client.post(f"{RECORDS}/999/retry"), 404, "RECORD_NOT_FOUND")


async def test_delete_cancels_unfired_reminders_and_keeps_finished(
    settings: Settings, database: Database
) -> None:
    fire = tomorrow_nine_beijing()
    async with records_app(settings) as h:
        created = await h.create("两件事")
        h.chat.script(
            [
                enrichment(
                    "两件事", intents=[intent("甲", fire), intent("乙", fire + timedelta(hours=1))]
                )
            ]
        )
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        first, second = (r["reminderId"] for r in record["reminders"])
        envelope(await h.client.post(f"/api/v1/reminders/{second}/complete", json={}), 200)
        record = await h.get(created["id"])
        assert {r["reminderId"]: r["status"] for r in record["reminders"]} == {
            first: "active",
            second: "done",
        }
        data = envelope(await h.client.delete(f"{RECORDS}/{created['id']}"), 200)
        assert data == {"remindersCancelled": 1, "remindersKept": 1}
        envelope(await h.client.get(f"{RECORDS}/{created['id']}"), 404, "RECORD_NOT_FOUND")
        envelope(await h.client.delete(f"{RECORDS}/{created['id']}"), 404, "RECORD_NOT_FOUND")
        reminder = envelope(await h.client.get(f"/api/v1/reminders/{first}"), 200)
        assert reminder["status"] == "cancelled"
        assert "records.record.deleted" in await h.event_types(created["id"])
        listed = envelope(await h.client.get(RECORDS), 200)
        assert listed["total"] == 0


async def test_accept_reminder_suggestion(settings: Settings, database: Database) -> None:
    fire = tomorrow_nine_beijing()
    async with records_app(settings) as h:
        created = await h.create("下周可能要去看牙")
        h.chat.script([enrichment("看牙", intents=[intent("看牙", fire, confidence=0.6)])])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        [suggestion] = record["reminderSuggestions"]
        assert record["reminders"] == []
        url = f"{RECORDS}/{created['id']}/reminder-suggestions/{suggestion['id']}/accept"
        data = envelope(await h.client.post(url), 200)
        [accepted] = data["reminderSuggestions"]
        assert accepted["accepted"] is True
        [reminder] = data["reminders"]
        assert reminder["reminderId"] == accepted["reminderId"]
        assert reminder["auto"] is False
        assert reminder["status"] == "active"
        again = envelope(await h.client.post(url), 200)
        assert again["reminderSuggestions"][0]["reminderId"] == accepted["reminderId"]
        reminders = envelope(await h.client.get("/api/v1/reminders"), 200)
        assert reminders["total"] == 1
        assert reminders["items"][0]["sourceRecordId"] == created["id"]
        # 撤销（取消提醒）后，记录上能看到它已取消
        envelope(await h.client.delete(f"/api/v1/reminders/{reminder['reminderId']}"), 200)
        record = await h.get(created["id"])
        assert record["reminders"][0]["status"] == "cancelled"
        envelope(
            await h.client.post(f"{RECORDS}/{created['id']}/reminder-suggestions/abc123/accept"),
            404,
            "NOT_FOUND",
        )
        envelope(
            await h.client.post(f"{RECORDS}/{created['id']}/reminder-suggestions/NOT-HEX/accept"),
            400,
            "INVALID_ARGUMENT",
        )


async def test_suggestion_shows_first_fire_time_by_rule(
    settings: Settings, database: Database
) -> None:
    """农历建议的卡片时间按规则算（不用模型换算的日期），和采纳后创建的提醒一致。"""
    fire = tomorrow_nine_beijing()
    lunar = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=3;BYMONTHDAY=29"
    async with records_app(settings) as h:
        created = await h.create("爸爸生日是农历三月廿九，到时候提醒我")
        h.chat.script(
            [
                enrichment(
                    "爸爸生日",
                    intents=[
                        intent("爸爸生日", fire, rrule=lunar, confidence=0.6),
                        intent("订蛋糕", fire, confidence=0.6),
                    ],
                )
            ]
        )
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        by_title = {s["title"]: s for s in record["reminderSuggestions"]}
        assert by_title["订蛋糕"]["nextFireAt"] == by_title["订蛋糕"]["fireAt"]
        birthday = by_title["爸爸生日"]
        assert birthday["nextFireAt"] is not None
        [item] = envelope(await h.client.get(RECORDS), 200)["items"]
        assert {s["title"]: s["nextFireAt"] for s in item["reminderSuggestions"]} == {
            "爸爸生日": birthday["nextFireAt"],
            "订蛋糕": by_title["订蛋糕"]["fireAt"],
        }
        url = f"{RECORDS}/{created['id']}/reminder-suggestions/{birthday['id']}/accept"
        data = envelope(await h.client.post(url), 200)
        [reminder] = data["reminders"]
        assert reminder["nextFireAt"] == birthday["nextFireAt"]
        # 已采纳的建议不再给时间，看对应的提醒
        accepted = {s["title"]: s["nextFireAt"] for s in data["reminderSuggestions"]}
        assert accepted["爸爸生日"] is None


async def test_accept_suggestion_rejected_by_reminders(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings, with_reminders=False) as h:
        created = await h.create("提醒我")
        h.chat.script(
            [enrichment("提醒", intents=[intent("提醒", tomorrow_nine_beijing(), confidence=0.6)])]
        )
        assert await h.run_jobs() == []
        [suggestion] = (await h.get(created["id"]))["reminderSuggestions"]
        assert suggestion["nextFireAt"] == suggestion["fireAt"]
        url = f"{RECORDS}/{created['id']}/reminder-suggestions/{suggestion['id']}/accept"
        body = envelope(await h.client.post(url), 400, "INVALID_ARGUMENT")
        assert body is None


async def test_auto_and_accepted_reminders_keep_advance(
    settings: Settings, database: Database
) -> None:
    fire = tomorrow_nine_beijing()
    lunar = "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=3;BYMONTHDAY=29"
    async with records_app(settings) as h:
        created = await h.create("爸爸生日是农历三月廿九，提前一个月、一周，当天早上 8 点提醒")
        h.chat.script(
            [
                enrichment(
                    "爸爸生日",
                    intents=[
                        intent("爸爸生日", fire, rrule=lunar, advance=["P30D", "P7D"]),
                        intent("准备礼物", fire, confidence=0.6, advance=["P3D"]),
                    ],
                )
            ]
        )
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        [suggestion] = record["reminderSuggestions"]
        url = f"{RECORDS}/{created['id']}/reminder-suggestions/{suggestion['id']}/accept"
        envelope(await h.client.post(url), 200)
        reminders = envelope(await h.client.get("/api/v1/reminders?pageSize=10"), 200)
        by_title = {r["title"]: r for r in reminders["items"]}
        assert by_title["爸爸生日"]["advance"] == ["P30D", "P7D"]
        assert by_title["爸爸生日"]["advanceLabel"] == "提前 30 天、1 周"
        assert by_title["爸爸生日"]["recurrenceLabel"].startswith("每年农历三月廿九")
        assert by_title["准备礼物"]["advance"] == ["P3D"]
