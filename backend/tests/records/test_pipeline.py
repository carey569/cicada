"""加工流水线（真实数据库 + fake 模型 + 真实 ffmpeg / jieba）：各类型提取、加工、提醒、断点续做、失败。"""

from pathlib import Path
from typing import Any

from sqlalchemy import text

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.llm import ProviderUnavailableError, Transcript, Utterance
from cicada.platform.llm.testing import fake_asr, fake_chat
from cicada.records.app.errors import LinkFetchError, TransientProcessingError
from cicada.records.app.ports import WebPage
from cicada.records.domain.reminder_rules import REASON_EXTERNAL, REASON_TOO_MANY
from tests.records.support import (
    RECORDS,
    RecordsHarness,
    enrichment,
    intent,
    make_audio,
    make_docx,
    make_encrypted_pdf,
    make_jpeg,
    make_pdf,
    records_app,
    records_settings,
    tomorrow_nine_beijing,
)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def chunk_rows(h: RecordsHarness, record_id: str) -> list[Any]:
    async with h.runtime.database.transaction() as session:
        rows = await session.execute(
            text(
                "SELECT idx, text, kind, embedding IS NULL AS no_vector, embed_model, "
                "search_tsv::text AS tsv FROM chunks WHERE record_id = :id ORDER BY idx"
            ),
            {"id": int(record_id)},
        )
        return list(rows)


# -- 文字 ---------------------------------------------------------------------------


async def test_text_record_full_pipeline_with_auto_reminder(
    settings: Settings, database: Database
) -> None:
    fire = tomorrow_nine_beijing()
    async with records_app(settings) as h:
        created = await h.create("明天上午 9 点提醒我给王老师回邮件")
        h.chat.script(
            [
                enrichment(
                    "给王老师回邮件",
                    summary="短内容不该有摘要",
                    tags=["工作", "#工作", "邮件"],
                    intents=[
                        intent("给王老师回邮件", fire),
                        intent("顺便看牙", fire, confidence=0.6),
                    ],
                )
            ]
        )
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["title"] == "给王老师回邮件"
        assert record["summary"] is None
        assert record["tags"] == ["工作", "邮件"]
        assert record["content"] == "明天上午 9 点提醒我给王老师回邮件"
        [reminder] = record["reminders"]
        assert reminder["status"] == "active"
        assert reminder["auto"] is True
        assert reminder["title"] == "给王老师回邮件"
        [suggestion] = record["reminderSuggestions"]
        assert suggestion["title"] == "顺便看牙"
        assert suggestion["accepted"] is False
        assert suggestion["reason"] is None
        rows = await chunk_rows(h, created["id"])
        assert len(rows) == 1
        assert rows[0].kind == "text"
        assert rows[0].embed_model == "test/char-bag@1024"
        assert "'邮件':" in rows[0].tsv
        assert await h.event_types(created["id"]) == [
            "records.record.created",
            "records.record.processed",
        ]
        # reminders 那边：来源是 capture，带来源记录
        listed = await h.client.get("/api/v1/reminders")
        [item] = listed.json()["data"]["items"]
        assert item["source"] == "capture"
        assert item["sourceRecordId"] == created["id"]


async def test_reminder_creation_is_capped_and_rejections_become_suggestions(
    settings: Settings, database: Database
) -> None:
    fire = tomorrow_nine_beijing()
    async with records_app(settings) as h:
        created = await h.create("一堆待办")
        intents = [intent(f"事项{i}", fire) for i in range(3)]
        intents.append(intent("非法规则", fire, rrule="FREQ=SECONDLY"))
        intents.append(intent("第五个", fire))
        h.chat.script([enrichment("待办", intents=intents)])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert [r["title"] for r in record["reminders"]] == ["事项0", "事项1", "事项2"]
        reasons = {s["title"]: s["reason"] for s in record["reminderSuggestions"]}
        assert reasons["非法规则"] == REASON_TOO_MANY
        assert reasons["第五个"] == REASON_TOO_MANY


async def test_rejected_reminder_is_downgraded_with_reason(
    settings: Settings, database: Database
) -> None:
    fire = tomorrow_nine_beijing()
    async with records_app(settings) as h:
        created = await h.create("每秒提醒我")
        h.chat.script([enrichment("每秒", intents=[intent("每秒", fire, rrule="FREQ=SECONDLY")])])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["reminders"] == []
        [suggestion] = record["reminderSuggestions"]
        assert suggestion["reason"]


async def test_without_reminders_module_intents_become_suggestions(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings, with_reminders=False) as h:
        created = await h.create("明天 9 点提醒我交报告")
        h.chat.script([enrichment("交报告", intents=[intent("交报告", tomorrow_nine_beijing())])])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["reminders"] == []
        assert record["reminderSuggestions"][0]["reason"] == "提醒服务不可用"


async def test_long_text_gets_summary_and_many_chunks(
    settings: Settings, database: Database
) -> None:
    body = "\n\n".join(f"第{i}段讲检索。" + "倒数排名融合很有用。" * 30 for i in range(5))
    async with records_app(settings) as h:
        created = await h.create(body)
        h.chat.script([enrichment("检索笔记", summary="讲了 RRF。", tags=["检索"])])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["summary"] == "讲了 RRF。"
        rows = await chunk_rows(h, created["id"])
        assert len(rows) > 1
        assert "'检索':" in rows[0].tsv
        # 第 0 块带 A 权重的标题标签
        assert "A" in rows[0].tsv
        assert all("A" not in r.tsv for r in rows[1:])


# -- 链接 ---------------------------------------------------------------------------


async def test_link_record_fetches_page_and_only_suggests_reminders(
    settings: Settings, database: Database
) -> None:
    url = "https://example.com/rrf"
    async with records_app(settings) as h:
        h.fetcher.results[url] = WebPage(
            final_url=url,
            text="RRF 把多路检索的结果合并。",
            title="倒数排名融合",
            site_name="示例站",
        )
        created = await h.create(f"这篇讲得清楚 {url}")
        assert created["kind"] == "link"
        assert created["note"] == "这篇讲得清楚"
        assert created["sourceUrl"] == url
        # 网页里写着「明天 9 点提醒我」：链接类只给建议
        h.chat.script(
            [
                enrichment(
                    "倒数排名融合",
                    intents=[intent("网页里的提醒", tomorrow_nine_beijing(), confidence=0.99)],
                )
            ]
        )
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["content"] == "倒数排名融合\nRRF 把多路检索的结果合并。"
        assert record["extras"]["web"]["siteName"] == "示例站"
        assert record["reminders"] == []
        [suggestion] = record["reminderSuggestions"]
        assert suggestion["reason"] == REASON_EXTERNAL
        user_message = fake_chat(h.llm).calls[0].request.messages[-1]
        assert "<note>这篇讲得清楚</note>" in str(user_message)


async def test_link_transient_failure_retries_then_degrades(
    settings: Settings, database: Database
) -> None:
    url = "https://example.com/slow"
    async with records_app(settings) as h:
        h.fetcher.results[url] = LinkFetchError("访问超时", transient=True)
        created = await h.create(url)
        error = await h.process(created["id"], attempt=1)
        assert isinstance(error, TransientProcessingError)
        record = await h.get(created["id"])
        assert record["status"] == "pending"
        assert record["error"]["code"] == "RECORD_PROCESSING_FAILED"
        # 最后一次尝试仍是临时错误：降级为 ready + link_fetch_failed，不让链接记录失败
        assert await h.process(created["id"], attempt=5) is None
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["warnings"] == ["link_fetch_failed"]
        assert record["content"] == url
        assert record["error"] is None
        assert record["retryable"] is True
        # 用户重试：从提取阶段重做，这次抓到了
        h.fetcher.results[url] = WebPage(final_url=url, text="终于打开了", title="慢网页")
        retried = await h.client.post(f"{RECORDS}/{created['id']}/retry")
        assert retried.status_code == 200
        assert retried.json()["data"]["status"] == "pending"
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["warnings"] == []
        assert "终于打开了" in record["content"]


async def test_blocked_link_is_ready_and_not_retryable(
    settings: Settings, database: Database
) -> None:
    url = "http://10.0.0.1/admin"
    async with records_app(settings) as h:
        h.fetcher.results[url] = LinkFetchError("这个地址不允许访问", blocked=True)
        created = await h.create(url)
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["warnings"] == ["link_fetch_blocked"]
        assert record["retryable"] is False
        response = await h.client.post(f"{RECORDS}/{created['id']}/retry")
        assert response.status_code == 409
        assert response.json()["code"] == "RECORD_NOT_RETRYABLE"


# -- 语音 ---------------------------------------------------------------------------


async def test_audio_record_is_transcoded_and_transcribed(
    settings: Settings, database: Database, tmp_path: Path
) -> None:
    audio = await make_audio(tmp_path / "voice.webm", seconds=1.2)
    async with records_app(settings) as h:
        fake_asr(h.llm).script(
            [
                Transcript(
                    text="明天早上八点去跑步。",
                    duration_ms=1200,
                    utterances=(Utterance(0, 1200, "明天早上八点去跑步。"),),
                    provider_log_id="log-1",
                )
            ]
        )
        h.chat.script([enrichment("晨跑计划", intents=[intent("去跑步", tomorrow_nine_beijing())])])
        body = await h.upload("voice.webm", audio, "audio/webm", caption="语音备忘")
        created = body["data"]
        assert created["kind"] == "audio"
        assert created["file"]["mime"] == "video/webm"
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["content"] == "明天早上八点去跑步。"
        assert record["extras"]["audio"]["durationMs"] == 1200
        assert record["extras"]["audio"]["utterances"][0]["text"] == "明天早上八点去跑步。"
        assert [r["title"] for r in record["reminders"]] == ["去跑步"]  # 语音也能自动建提醒
        [(size, fmt)] = fake_asr(h.llm).calls
        assert fmt == "mp3"  # ASR 模型配置的第一个格式
        assert size > 0


async def test_silent_audio_gets_fallback_title_without_model_call(
    settings: Settings, database: Database, tmp_path: Path
) -> None:
    audio = await make_audio(tmp_path / "silent.webm", seconds=1.0, silent=True)
    async with records_app(settings) as h:
        fake_asr(h.llm).script([Transcript(text="", duration_ms=65_000)])
        created = (await h.upload("silent.webm", audio, "audio/webm"))["data"]
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["warnings"] == ["silent_audio"]
        assert record["title"] == "语音记录 01:05"
        assert fake_chat(h.llm).calls == []


async def test_audio_too_long_and_undecodable_audio_fail(
    settings: Settings, database: Database, tmp_path: Path
) -> None:
    long_audio = await make_audio(tmp_path / "long.webm", seconds=3)
    async with records_app(settings, records=records_settings(max_audio_seconds=1)) as h:
        created = (await h.upload("long.webm", long_audio, "audio/webm"))["data"]
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "failed"
        assert record["error"]["code"] == "AUDIO_TOO_LONG"
        assert record["retryable"] is True
        assert fake_asr(h.llm).calls == []
        assert "records.record.failed" in await h.event_types(created["id"])
        # 文件头像 webm，实际解不开
        broken = long_audio[:200] + b"\x00" * 50
        created = (await h.upload("broken.webm", broken, "audio/webm"))["data"]
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "failed"
        assert record["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"


async def test_checkpoint_resume_does_not_transcribe_again(
    settings: Settings, database: Database, tmp_path: Path
) -> None:
    audio = await make_audio(tmp_path / "voice.webm", seconds=1)
    async with records_app(settings) as h:
        fake_asr(h.llm).script([Transcript(text="记一下", duration_ms=1000)])
        h.chat.script([ProviderUnavailableError("down", provider="fake")])
        created = (await h.upload("voice.webm", audio, "audio/webm"))["data"]
        error = await h.process(created["id"], attempt=1)
        assert isinstance(error, TransientProcessingError)
        assert (await h.get(created["id"]))["status"] == "pending"
        h.chat.script([enrichment("记一下")])
        assert await h.process(created["id"], attempt=2) is None
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["title"] == "记一下"
        assert len(fake_asr(h.llm).calls) == 1  # 第二次从检查点继续，没有再调 ASR


# -- 图片、文档 --------------------------------------------------------------------------


async def test_image_record_uses_vision(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        h.chat.script(
            [
                {
                    "ocr_text": "Q1 计划\n上线检索",
                    "description": "一块白板",
                    "image_type": "whiteboard",
                },
                enrichment("Q1 计划白板"),
            ]
        )
        created = (await h.upload("board.jpg", make_jpeg(gps=True), "image/jpeg", caption="白板"))[
            "data"
        ]
        assert created["kind"] == "image"
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["content"] == "【图片文字】\nQ1 计划\n上线检索\n\n【画面描述】\n一块白板"
        assert record["extras"]["image"] == {"imageType": "whiteboard"}
        assert record["title"] == "Q1 计划白板"


async def test_pdf_with_scanned_page_is_ocred(settings: Settings, database: Database) -> None:
    pdf = make_pdf(["Quarterly report for the search project\nRevenue grew a lot", None])
    async with records_app(settings) as h:
        h.chat.script(
            [
                {"ocr_text": "扫描页的文字", "description": "", "image_type": "document"},
                enrichment("季度报告"),
            ]
        )
        created = (await h.upload("report.pdf", pdf, "application/pdf"))["data"]
        assert created["kind"] == "file"
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["content"].startswith("【第 1 页】\nQuarterly report")
        assert "【第 2 页】\n扫描页的文字" in record["content"]
        pages = record["extras"]["pages"]
        assert [p["ocr"] for p in pages] == [False, True]
        assert record["content"][pages[1]["charStart"] : pages[1]["charEnd"]].startswith(
            "【第 2 页】"
        )


async def test_pdf_ocr_is_limited(settings: Settings, database: Database) -> None:
    pdf = make_pdf([None, None, None])
    async with records_app(settings, records=records_settings(pdf_ocr_max_pages=2)) as h:
        h.chat.script(
            [
                {"ocr_text": "一", "description": "", "image_type": "document"},
                {"ocr_text": "二", "description": "", "image_type": "document"},
                enrichment("扫描件"),
            ]
        )
        created = (await h.upload("scan.pdf", pdf, "application/pdf"))["data"]
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["warnings"] == ["pdf_ocr_truncated"]
        assert record["extras"]["pages"][2]["skipped"] is True


async def test_encrypted_pdf_docx_and_text_files(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        encrypted = (await h.upload("合同.pdf", make_encrypted_pdf(), "application/pdf"))["data"]
        h.chat.script([enrichment("会议纪要"), enrichment("购物清单")])
        docx = (
            await h.upload("纪要.docx", make_docx(["会议纪要", "决定上线"], [["人", "事"]]), DOCX)
        )["data"]
        note = (await h.upload("list.md", "# 清单\n- 牛奶".encode(), "text/markdown"))["data"]
        assert note["file"]["mime"] == "text/markdown"
        assert await h.run_jobs() == []
        record = await h.get(encrypted["id"])
        assert record["status"] == "ready"
        assert record["warnings"] == ["pdf_encrypted"]
        assert record["title"] == "合同.pdf"  # 没有内容：不调模型，用文件名
        record = await h.get(docx["id"])
        assert record["content"] == "会议纪要\n决定上线\n人 | 事"
        record = await h.get(note["id"])
        assert record["content"] == "# 清单\n- 牛奶"


# -- 失败与重试 ---------------------------------------------------------------------------


async def test_missing_file_fails_permanently(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        created = (await h.upload("a.jpg", make_jpeg(), "image/jpeg"))["data"]
        for path in (settings.data_dir / "files").rglob("*"):
            if path.is_file():
                path.unlink()
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "failed"
        assert record["error"]["code"] == "RECORD_FILE_MISSING"


async def test_transient_error_on_last_attempt_fails(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        created = (await h.upload("a.jpg", make_jpeg(), "image/jpeg"))["data"]
        h.chat.script([ProviderUnavailableError("down", provider="fake")])
        assert await h.process(created["id"], attempt=5, max_attempts=5) is None
        record = await h.get(created["id"])
        assert record["status"] == "failed"
        assert record["error"]["code"] == "RECORD_PROCESSING_FAILED"


async def test_invalid_enrichment_falls_back_and_retry_keeps_user_title(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        created = await h.create("周末去爬山\n带上相机")
        h.chat.script(["不是 JSON", "还不是"])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["title"] == "周末去爬山"
        assert record["warnings"] == ["enrich_failed"]
        patched = await h.client.patch(f"{RECORDS}/{created['id']}", json={"title": "我的爬山计划"})
        assert patched.status_code == 200
        assert (await h.client.post(f"{RECORDS}/{created['id']}/retry")).status_code == 200
        h.chat.script([enrichment("模型标题", tags=["户外"])])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["title"] == "我的爬山计划"
        assert record["tags"] == ["户外"]
        assert record["warnings"] == []


async def test_record_deleted_during_processing_is_discarded(
    settings: Settings, database: Database
) -> None:
    url = "https://example.com/x"
    async with records_app(settings) as h:
        created = await h.create(url)

        class DeletingFetcher:
            async def fetch(self, target: str) -> WebPage:
                response = await h.client.delete(f"{RECORDS}/{created['id']}")
                assert response.status_code == 200
                return WebPage(final_url=target, text="正文")

        h.fetcher.results[url] = None
        original = h.fetcher.fetch
        h.fetcher.fetch = DeletingFetcher().fetch  # type: ignore[method-assign]
        try:
            assert await h.run_jobs() == []
        finally:
            h.fetcher.fetch = original  # type: ignore[method-assign]
        assert (await h.client.get(f"{RECORDS}/{created['id']}")).status_code == 404
        async with h.runtime.database.transaction() as session:
            status = (
                await session.execute(
                    text(
                        "SELECT status, deleted_at IS NOT NULL AS deleted FROM records WHERE id = :id"
                    ),
                    {"id": int(created["id"])},
                )
            ).one()
        assert status.deleted
        assert status.status == "processing"  # 不改状态，丢弃结果
        assert await chunk_rows(h, created["id"]) == []


async def test_embedding_failure_keeps_keyword_search_and_reindex_fixes_it(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        h.embedder.fail = True
        created = await h.create("今天读了倒数排名融合的论文")
        h.chat.script([enrichment("读论文", tags=["检索"])])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        assert record["status"] == "ready"
        assert record["warnings"] == ["embedding_failed"]
        rows = await chunk_rows(h, created["id"])
        assert rows[0].no_vector
        found = await h.client.get(RECORDS, params={"q": "论文"})
        data = found.json()["data"]
        assert data["degraded"] == ["vector"]
        assert [i["id"] for i in data["items"]] == [created["id"]]
        # 嵌入恢复后 cicada reindex 补上
        h.embedder.fail = False
        reindex = h.runtime.exports.get("records", "cli.reindex")
        report = await reindex(batch_size=10, tokens_only=False)  # type: ignore[operator]
        assert report.ok
        assert await h.run_jobs(["records.reindex"]) == []
        rows = await chunk_rows(h, created["id"])
        assert not rows[0].no_vector
        assert (await h.get(created["id"]))["warnings"] == []


async def test_duplicate_job_for_ready_record_is_noop(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        created = await h.create("只处理一次")
        assert await h.run_jobs() == []
        calls = len(fake_chat(h.llm).calls)
        assert await h.process(created["id"]) is None
        assert len(fake_chat(h.llm).calls) == calls
        assert await h.process(999_999) is None  # 不存在的记录
