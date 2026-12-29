"""对外导出：agent.search、agent.read、agent.capture_text、data_export.dump、cli.reindex；模块组装。"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from cicada.bootstrap import build_runtime
from cicada.notifications.module import build as build_notifications
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.modules import CLI_REINDEX, CommandReport, Reindexer
from cicada.records.app.agent_views import (
    RecordContentView,
    RecordHitView,
    RecordRefView,
    RecordReminderView,
)
from cicada.records.domain.errors import InvalidRecordError, RecordNotFoundError
from cicada.records.module import build as build_records
from cicada.reminders.module import build as build_reminders
from tests.records.support import (
    RECORDS,
    RecordsHarness,
    WebPage,
    enrichment,
    intent,
    make_jpeg,
    records_app,
    tomorrow_nine_beijing,
)


def export(h: RecordsHarness, name: str) -> Any:
    value = h.runtime.exports.get("records", name)
    assert value is not None, name
    return value


async def test_agent_capture_text_search_and_read(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        capture = export(h, "agent.capture_text")
        ref = await capture("明天要交季度报告，记一下", tags=["工作"])
        assert isinstance(ref, RecordRefView)
        assert ref.kind == "text"
        assert ref.title is None
        link = await capture("https://example.com/report", origin="capture")
        assert link.kind == "link"
        with pytest.raises(InvalidRecordError):
            await capture("x", origin="robot")
        with pytest.raises(InvalidRecordError):
            await capture("   ")
        h.chat.script([enrichment("季度报告", tags=["模型标签"]), enrichment("报告链接")])
        assert await h.run_jobs() == []
        record = await h.get(str(ref.record_id))
        assert record["origin"] == "chat"
        assert record["tags"] == ["工作"]  # 调用方给的标签视为用户标签，加工不覆盖

        search = export(h, "agent.search")
        hits = await search("季度报告")
        assert hits
        assert all(isinstance(hit, RecordHitView) for hit in hits)
        top = hits[0]
        assert top.record_id == ref.record_id
        assert top.title == "季度报告"
        assert top.kind == "text"
        assert len(top.snippet) <= 300
        assert top.created_at.tzinfo is not None
        assert top.score > 0
        assert (
            await search("季度报告", kinds=["link"], limit=1)
            == [h for h in await search("季度报告", kinds=["link"]) if h.kind == "link"][:1]
        )
        future = datetime.now(UTC) + timedelta(days=1)
        assert await search("季度报告", since=future) == []
        with pytest.raises(InvalidRecordError):
            await search("x", kinds=["video"])
        # 只返回加工完成的记录
        pending = await capture("季度报告的草稿还没写完")
        assert pending.record_id not in [hit.record_id for hit in await search("季度报告草稿")]

        read = export(h, "agent.read")
        content = await read(ref.record_id)
        assert isinstance(content, RecordContentView)
        assert content.text == "明天要交季度报告，记一下"
        assert content.offset == 0
        assert content.next_offset is None
        assert content.total_chars == len(content.text)
        assert content.source_url is None
        part = await read(ref.record_id, offset=4, max_chars=3)
        assert part.text == "季度报"
        assert part.offset == 4
        assert part.next_offset == 7
        with pytest.raises(RecordNotFoundError):
            await read(999_999)
        assert (await h.client.delete(f"/api/v1/records/{ref.record_id}")).status_code == 200
        with pytest.raises(RecordNotFoundError):
            await read(ref.record_id)


async def test_agent_search_and_read_include_created_reminders(
    settings: Settings, database: Database
) -> None:
    """记录加工时自动创建、采纳建议创建的提醒随 agent.search / agent.read 导出，带 reminders 那边的当前状态。"""
    fire = tomorrow_nine_beijing()
    async with records_app(settings) as h:
        created = await h.create("明天上午 9 点提醒我整理黄山的照片，顺便备份一下")
        plain = await h.create("黄山的门票价格记录")
        h.chat.script(
            [
                enrichment(
                    "整理黄山的照片",
                    intents=[
                        intent("整理黄山的照片", fire),
                        intent("备份照片", fire, confidence=0.6),
                    ],
                ),
                enrichment("黄山门票"),
            ]
        )
        assert await h.run_jobs() == []
        record_id = int(created["id"])
        search = export(h, "agent.search")
        read = export(h, "agent.read")

        hits = {hit.record_id: hit for hit in await search("黄山")}
        [auto] = hits[record_id].reminders
        assert isinstance(auto, RecordReminderView)
        assert auto.title == "整理黄山的照片"
        assert auto.status == "active"
        assert auto.auto is True
        assert auto.fire_at == fire
        assert auto.next_fire_at == fire
        assert auto.rrule is None
        assert hits[int(plain["id"])].reminders == ()
        assert (await read(int(plain["id"]))).reminders == ()
        assert (await read(record_id)).reminders == (auto,)

        # 采纳建议创建的提醒：auto 为 False；取消后导出的是当前状态
        record = await h.get(created["id"])
        [suggestion] = record["reminderSuggestions"]
        url = f"{RECORDS}/{created['id']}/reminder-suggestions/{suggestion['id']}/accept"
        assert (await h.client.post(url)).status_code == 200
        cancelled = await h.client.delete(f"/api/v1/reminders/{auto.reminder_id}")
        assert cancelled.status_code == 200
        content = await read(record_id)
        assert [(r.title, r.status, r.auto) for r in content.reminders] == [
            ("整理黄山的照片", "cancelled", True),
            ("备份照片", "active", False),
        ]
        assert content.reminders[0].next_fire_at is None
        [hit] = [hit for hit in await search("黄山") if hit.record_id == record_id]
        assert hit.reminders == content.reminders


async def test_agent_update_record_appends_note_and_reindexes(
    settings: Settings, database: Database
) -> None:
    url = "https://example.com/lm"
    async with records_app(settings) as h:
        h.fetcher.results[url] = WebPage(final_url=url, text="", title="模型检测工具")
        created = await h.create(url)
        h.chat.script([enrichment("模型检测工具")])
        assert await h.run_jobs() == []
        record_id = int(created["id"])
        assert h.fetcher.calls == [url]

        update = export(h, "agent.update_record")
        ref = await update(
            record_id,
            append_note="LM Fingerprint Detector，用来识别 API 背后接入的是哪个大模型",
            title="模型指纹检测工具",
            tags=["工具", "API"],
        )
        assert isinstance(ref, RecordRefView)
        assert ref.record_id == record_id
        assert ref.title == "模型指纹检测工具"
        pending = await h.get(created["id"])
        assert pending["status"] == "pending"
        assert pending["title"] == "模型指纹检测工具"
        assert pending["tags"] == ["工具", "api"]
        assert pending["note"] == "LM Fingerprint Detector，用来识别 API 背后接入的是哪个大模型"
        assert pending["rawText"] == url

        assert await h.run_jobs() == []
        # 只重建索引：不重新抓网页，也不重新调用加工模型
        assert h.fetcher.calls == [url]
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        content = await export(h, "agent.read")(record_id)
        assert content.note == pending["note"]
        hits = await export(h, "agent.search")("Fingerprint")
        assert [hit.record_id for hit in hits] == [record_id]
        assert "Fingerprint" in hits[0].snippet


async def test_data_export_dump(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        first = await h.create("第一条笔记")
        image = make_jpeg()
        uploaded = (await h.upload("照片.jpg", image, "image/jpeg", caption="白板"))["data"]
        h.chat.script(
            [
                enrichment("第一条", tags=["笔记"]),
                {"ocr_text": "文字", "description": "白板", "image_type": "whiteboard"},
                enrichment("白板照片"),
            ]
        )
        assert await h.run_jobs() == []
        removed = await h.create("要删除的")
        assert (await h.client.delete(f"/api/v1/records/{removed['id']}")).status_code == 200
        entries = dict(await export(h, "data_export.dump")())
        summary = json.loads(entries["records/records.json"])
        assert [r["id"] for r in summary] == [first["id"], uploaded["id"]]
        assert summary[0]["title"] == "第一条"
        assert summary[0]["content"] == "第一条笔记"
        files = [path for path in entries if path.startswith("files/")]
        assert len(files) == 1
        assert files[0].endswith(".jpg")
        assert entries[files[0]] == image
        assert summary[1]["files"] == files
        markdown = [path for path in entries if path.endswith(".md")]
        assert len(markdown) == 2
        month = datetime.now(UTC).astimezone().strftime("%Y-%m")
        note = entries[next(p for p in markdown if p.endswith(f"/{first['id']}.md"))].decode()
        assert note.startswith("# 第一条\n")
        assert "#笔记" in note
        assert "## 原文\n\n第一条笔记" in note
        photo = entries[next(p for p in markdown if p.endswith(f"/{uploaded['id']}.md"))].decode()
        assert f"](../../{files[0]})" in photo
        assert "## 正文" in photo
        assert all(p.startswith("records/") and len(p.split("/")[1]) == 7 for p in markdown)
        assert month


async def test_cli_reindex_tokens_and_embeddings(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        ids = []
        for i in range(3):
            created = await h.create(f"第{i}条关于检索融合的笔记")
            ids.append(created["id"])
        h.chat.script([enrichment(f"笔记{i}", tags=["检索"]) for i in range(3)])
        assert await h.run_jobs() == []
        reindex = export(h, CLI_REINDEX)
        assert isinstance(reindex, Reindexer)
        bad = await reindex(batch_size=0, tokens_only=False)
        assert isinstance(bad, CommandReport)
        assert not bad.ok
        async with database.transaction() as session:
            await session.execute(text("UPDATE chunks SET search_tsv = ''::tsvector"))
        report = await reindex(batch_size=2, tokens_only=True)
        assert report.ok
        assert "分词" in report.lines[0]
        assert await h.run_jobs(["records.reindex"]) == []
        found = await h.client.get("/api/v1/records", params={"q": "检索"})
        assert {i["id"] for i in found.json()["data"]["items"]} == set(ids)
        # 换嵌入模型：全部分块重算向量
        h.embedder.model = "test/char-bag-v2@1024"
        report = await reindex(batch_size=2, tokens_only=False)
        assert report.ok
        assert await h.run_jobs(["records.reindex"]) == []
        async with database.transaction() as session:
            models = (
                (await session.execute(text("SELECT DISTINCT embed_model FROM chunks")))
                .scalars()
                .all()
            )
        assert models == ["test/char-bag-v2@1024"]


def test_module_wiring(settings: Settings) -> None:
    runtime = build_runtime(
        settings, process="worker", builders=[build_notifications, build_reminders, build_records]
    )
    exports = runtime.exports
    for name in (
        "agent.search",
        "agent.read",
        "agent.capture_text",
        "data_export.dump",
        CLI_REINDEX,
    ):
        assert exports.get("records", name) is not None
    [(_, reindexer)] = exports.find(CLI_REINDEX)
    assert isinstance(reindexer, Reindexer)
    assert {"records.process", "records.reindex"} <= set(runtime.job_handlers().types())
    codes = {info.code: info.status for info in runtime.errors.codes()}
    assert codes["RECORD_NOT_FOUND"] == 404
    assert codes["RECORD_NOT_RETRYABLE"] == 409
    assert codes["RECORD_CONTENT_IMMUTABLE"] == 409
    assert codes["FILE_TOO_LARGE"] == 413
    assert codes["UNSUPPORTED_MEDIA_TYPE"] == 415
    paths = {route.path for router in runtime.routers() for route in router.routes}  # type: ignore[attr-defined]
    assert {
        "/records",
        "/records/files",
        "/records/{record_id}",
        "/records/{record_id}/retry",
        "/records/{record_id}/file",
        "/records/{record_id}/reminder-suggestions/{suggestion_id}/accept",
    } <= paths
    assert any(getattr(step, "__name__", "") == "purge_step" for step in runtime.maintenance._steps)
