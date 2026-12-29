"""领域模型：创建（链接识别、按类型分类）、状态机、检查点、重试规则、用户编辑、不可变。"""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from cicada.records.domain.errors import (
    InvalidRecordError,
    RecordNotRetryableError,
    RecordStateError,
    ReminderSuggestionNotFoundError,
)
from cicada.records.domain.links import find_urls, single_link
from cicada.records.domain.model import (
    Checkpoint,
    ContentSource,
    CreatedReminder,
    FileInfo,
    ProcessingStatus,
    Record,
    RecordError,
    RecordKind,
    RecordWarning,
    ReminderIntent,
    ReminderSuggestion,
    format_duration,
    kind_for_mime,
    normalize_tag,
    normalize_tags,
    normalize_text,
    reuse_vocabulary,
)

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
ERR = RecordError("RECORD_PROCESSING_FAILED", "超时")


def text_record(text: str = "今天跑了 5 公里") -> Record:
    record = Record.capture_text(text, captured_at=NOW)
    record.id = 1
    return record


def processing(record: Record | None = None) -> Record:
    record = record or text_record()
    record.start_processing()
    return record


def ready(record: Record | None = None, warnings: list[str] | None = None) -> Record:
    record = processing(record)
    record.mark_extracted(record.raw_text, ContentSource.RAW, warnings=warnings or [])
    record.apply_enrichment(title="t", summary="", tags=[])
    record.record_reminders()
    record.mark_ready(NOW)
    return record


# -- 链接识别 -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "url", "note"),
    [
        ("https://example.com/rrf", RecordKind.LINK, "https://example.com/rrf", ""),
        (
            "这篇讲 RRF 讲得清楚 https://example.com/rrf",
            RecordKind.LINK,
            "https://example.com/rrf",
            "这篇讲 RRF 讲得清楚",
        ),
        (
            "看这个：https://example.com/a，很好",
            RecordKind.LINK,
            "https://example.com/a",
            "看这个： ，很好",
        ),
        ("（见 https://example.com/b）", RecordKind.LINK, "https://example.com/b", "（见 ）"),
        (
            "https://example.com/x. 结尾有句号",
            RecordKind.LINK,
            "https://example.com/x",
            ". 结尾有句号",
        ),
        ("两个链接 https://a.example https://b.example", RecordKind.TEXT, None, ""),
        ("没有链接的文字", RecordKind.TEXT, None, ""),
        ("ftp://example.com 不算链接", RecordKind.TEXT, None, ""),
    ],
)
def test_capture_text_detects_single_link(
    text: str, kind: RecordKind, url: str | None, note: str
) -> None:
    record = Record.capture_text(text, captured_at=NOW)
    assert record.kind is kind
    assert record.source_url == url
    assert record.raw_text == text
    assert record.status is ProcessingStatus.PENDING
    if kind is RecordKind.LINK:
        assert record.note() == note.replace("  ", " ").strip()


def test_find_urls_strips_trailing_punctuation_and_handles_brackets() -> None:
    assert find_urls("看 https://example.com/a?b=1). 和 http://x.example/path，") == [
        "https://example.com/a?b=1",
        "http://x.example/path",
    ]
    assert find_urls("【https://example.com/c】") == ["https://example.com/c"]
    assert single_link("纯文字") is None


def test_capture_text_rejects_blank_and_naive_time() -> None:
    with pytest.raises(InvalidRecordError):
        Record.capture_text("   \n", captured_at=NOW)
    with pytest.raises(InvalidRecordError):
        Record.capture_text("x", captured_at=datetime(2026, 12, 7, 10, 0))


def test_capture_text_with_tags_marks_them_as_user_tags() -> None:
    record = Record.capture_text("x", captured_at=NOW, tags=["#Work", "工作"])
    assert record.tags == ["work", "工作"]
    assert record.tags_by_user


@pytest.mark.parametrize(
    ("mime", "kind"),
    [
        ("image/jpeg", RecordKind.IMAGE),
        ("image/png", RecordKind.IMAGE),
        ("image/webp", RecordKind.IMAGE),
        ("image/gif", RecordKind.IMAGE),
        ("audio/mp4", RecordKind.AUDIO),
        ("audio/ogg", RecordKind.AUDIO),
        ("video/webm", RecordKind.AUDIO),
        ("video/mp4", RecordKind.AUDIO),
        ("application/pdf", RecordKind.FILE),
        ("text/plain", RecordKind.FILE),
        ("application/octet-stream", RecordKind.FILE),
    ],
)
def test_capture_file_kind_follows_real_mime(mime: str, kind: RecordKind) -> None:
    assert kind_for_mime(mime) is kind
    record = Record.capture_file(
        7, FileInfo("a.bin", mime, 10), caption="  附言 ", captured_at=NOW, duplicate_of=3
    )
    assert record.kind is kind
    assert record.raw_text == "附言"
    assert record.note() == "附言"
    assert record.meta["duplicate_of"] == 3


# -- 可检索文本与兜底标题 ---------------------------------------------------------


def test_indexable_text_puts_note_before_content_and_falls_back_to_filename() -> None:
    link = Record.capture_text("附言 https://example.com/a", captured_at=NOW)
    link.start_processing()
    link.mark_extracted("网页标题\n正文", ContentSource.WEB)
    assert link.indexable_text() == "附言\n\n网页标题\n正文"
    file = Record.capture_file(
        1, FileInfo("合同.zip", "application/zip", 1), caption="", captured_at=NOW
    )
    assert file.indexable_text() == "合同.zip"
    assert file.fallback_title() == "合同.zip"


def test_supplement_appends_to_note_and_is_searchable_without_changing_original() -> None:
    link = Record.capture_text("https://example.com/a", captured_at=NOW)
    ready(link)
    before = (
        link.raw_text,
        link.kind,
        link.source_url,
        link.file_id,
        link.captured_at,
    )
    link.append_supplement("  这是用来检测 API 背后模型的工具  ")
    assert link.raw_text == "https://example.com/a"
    assert link.supplement() == "这是用来检测 API 背后模型的工具"
    assert link.note() == "这是用来检测 API 背后模型的工具"
    assert link.indexable_text() == "这是用来检测 API 背后模型的工具\n\nhttps://example.com/a"
    assert (link.raw_text, link.kind, link.source_url, link.file_id, link.captured_at) == before

    text = text_record("第一条笔记")
    ready(text)
    text.append_supplement("后来补充的内容")
    assert text.note() == "后来补充的内容"
    assert text.indexable_text() == "第一条笔记\n\n后来补充的内容"

    text.append_supplement("再补一句")
    assert text.supplement() == "后来补充的内容\n\n再补一句"
    with pytest.raises(InvalidRecordError):
        text.append_supplement("   ")


def test_supplement_requires_ready_record_and_keeps_prior_checkpoints() -> None:
    pending = text_record()
    with pytest.raises(InvalidRecordError):
        pending.request_reindex()
    done = ready()
    done.append_supplement("补充")
    done.request_reindex()
    assert done.status is ProcessingStatus.PENDING
    assert done.checkpoints == {
        Checkpoint.EXTRACTED,
        Checkpoint.ENRICHED,
        Checkpoint.REMINDERS_SCHEDULED,
    }
    done.start_processing()
    done.mark_ready(NOW)
    assert done.status is ProcessingStatus.READY


def test_fallback_titles_by_kind() -> None:
    line = "第一行" + "很长" * 20
    assert text_record(line + "\n第二行").fallback_title() == line[:20]
    audio = Record.capture_file(1, FileInfo("a.webm", "video/webm", 1), caption="", captured_at=NOW)
    audio.meta["asr"] = {"durationMs": 83_000}
    assert audio.fallback_title() == "语音记录 01:23"
    image = Record.capture_file(1, FileInfo(None, "image/png", 1), caption="", captured_at=NOW)
    assert image.fallback_title() == "图片"
    assert format_duration(3_600_000) == "60:00"


def test_normalize_text() -> None:
    assert normalize_text("a  \r\nb\r\n\r\n\r\n\r\nc  ") == "a\nb\n\nc"


# -- 状态机 -------------------------------------------------------------------


def test_happy_path_through_all_checkpoints() -> None:
    record = processing()
    assert record.process_attempts == 1
    record.mark_extracted("正文", ContentSource.RAW, meta_patch={"x": 1})
    record.apply_enrichment(title="标题", summary="摘要", tags=["运动"])
    record.record_reminders()
    record.mark_ready(NOW, warnings=[RecordWarning.EMBEDDING_FAILED])
    assert record.status is ProcessingStatus.READY
    assert record.checkpoints == set(Checkpoint)
    assert record.processed_at == NOW
    assert record.meta["x"] == 1
    assert record.warnings == ["embedding_failed"]


@pytest.mark.parametrize(
    "status", [ProcessingStatus.PROCESSING, ProcessingStatus.READY, ProcessingStatus.FAILED]
)
def test_start_processing_only_from_pending(status: ProcessingStatus) -> None:
    record = text_record()
    record.status = status
    with pytest.raises(RecordStateError):
        record.start_processing()


def test_resume_processing_allows_processing_and_pending() -> None:
    record = processing()
    record.resume_processing()
    assert record.status is ProcessingStatus.PROCESSING
    assert record.process_attempts == 2
    pending = text_record()
    pending.resume_processing()
    assert pending.status is ProcessingStatus.PROCESSING
    done = ready()
    with pytest.raises(RecordStateError):
        done.resume_processing()


@pytest.mark.parametrize(
    "status", [ProcessingStatus.PENDING, ProcessingStatus.READY, ProcessingStatus.FAILED]
)
def test_pipeline_steps_require_processing(status: ProcessingStatus) -> None:
    record = text_record()
    record.status = status
    with pytest.raises(RecordStateError):
        record.mark_extracted("x", ContentSource.RAW)
    with pytest.raises(RecordStateError):
        record.mark_ready(NOW)
    with pytest.raises(RecordStateError):
        record.mark_retryable_failure(ERR)


def test_retryable_failure_goes_back_to_pending_and_failure_is_final() -> None:
    record = processing()
    record.mark_retryable_failure(ERR)
    assert record.status is ProcessingStatus.PENDING
    assert record.error == ERR
    record.start_processing()
    record.mark_failed(ERR)
    assert record.status is ProcessingStatus.FAILED
    with pytest.raises(RecordStateError):
        record.mark_failed(ERR)


def test_mark_extracted_truncates_long_content() -> None:
    record = processing()
    record.mark_extracted("x" * 20, ContentSource.RAW, max_chars=10)
    assert record.content == "x" * 10
    assert record.warnings == ["content_truncated"]


# -- 重试 ---------------------------------------------------------------------


def test_failed_record_retry_keeps_checkpoints() -> None:
    record = processing()
    record.mark_extracted("正文", ContentSource.RAW)
    record.mark_failed(ERR)
    record.request_retry()
    assert record.status is ProcessingStatus.PENDING
    assert record.checkpoints == {Checkpoint.EXTRACTED}
    assert record.process_attempts == 0
    assert record.error is None


@pytest.mark.parametrize(
    ("warning", "kept"),
    [
        (RecordWarning.LINK_FETCH_FAILED, set()),
        (RecordWarning.ENRICH_FAILED, {Checkpoint.EXTRACTED}),
        (
            RecordWarning.EMBEDDING_FAILED,
            {Checkpoint.EXTRACTED, Checkpoint.ENRICHED, Checkpoint.REMINDERS_SCHEDULED},
        ),
    ],
)
def test_ready_with_retryable_warning_clears_matching_checkpoints(
    warning: str, kept: set[Checkpoint]
) -> None:
    record = ready()
    record.warnings = [warning]
    assert record.retryable
    record.request_retry()
    assert record.status is ProcessingStatus.PENDING
    assert record.checkpoints == kept
    assert warning not in record.warnings


@pytest.mark.parametrize(
    "warnings",
    [
        [],
        [RecordWarning.LINK_FETCH_BLOCKED],
        [RecordWarning.SILENT_AUDIO, RecordWarning.PDF_ENCRYPTED],
    ],
)
def test_ready_without_retryable_warning_cannot_retry(warnings: list[str]) -> None:
    record = ready()
    record.warnings = list(warnings)
    assert not record.retryable
    with pytest.raises(RecordNotRetryableError):
        record.request_retry()


@pytest.mark.parametrize("status", [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING])
def test_unfinished_record_cannot_retry(status: ProcessingStatus) -> None:
    record = text_record()
    record.status = status
    with pytest.raises(RecordNotRetryableError):
        record.request_retry()


# -- 加工结果、提醒 -------------------------------------------------------------


def test_user_edited_title_and_tags_survive_enrichment() -> None:
    record = text_record()
    assert record.edit(title="  我的 标题 ", tags=["#跑步", "跑步", "Run"]) == ["title", "tags"]
    assert record.title == "我的 标题"
    assert record.tags == ["跑步", "run"]
    record.start_processing()
    record.apply_enrichment(title="模型标题", summary="摘要", tags=["模型标签"])
    assert record.title == "我的 标题"
    assert record.tags == ["跑步", "run"]
    assert record.summary == "摘要"


def test_edit_validation() -> None:
    record = text_record()
    with pytest.raises(InvalidRecordError):
        record.edit(title="   ")
    with pytest.raises(InvalidRecordError):
        record.edit(title="长" * 201)
    with pytest.raises(InvalidRecordError):
        record.edit(tags=[f"t{i}" for i in range(11)])
    assert record.edit() == []


def _intent(title: str = "交周报", confidence: float = 0.9) -> ReminderIntent:
    return ReminderIntent(title, NOW + timedelta(days=1), None, "", confidence, title)


def test_reminders_and_suggestions_are_deduplicated_by_fingerprint() -> None:
    record = processing()
    suggestion = ReminderSuggestion.from_intent(_intent("看牙", 0.6))
    record.apply_enrichment(
        title="t",
        summary="",
        tags=[],
        pending_reminders=[_intent()],
        suggestions=[suggestion, suggestion],
    )
    assert record.pending_reminders == [_intent()]
    assert len(record.reminder_suggestions) == 1
    created = CreatedReminder(45, _intent().fingerprint(), "交周报", NOW, None)
    record.add_created_reminder(created)
    record.record_reminders([created])
    assert record.reminders_created == [created]
    assert record.pending_reminders == []
    assert Checkpoint.REMINDERS_SCHEDULED in record.checkpoints
    assert record.known_reminder_ids() == [45]


def test_accept_suggestion_and_reenrichment_keeps_accepted() -> None:
    record = processing()
    suggestion = ReminderSuggestion.from_intent(_intent("看牙", 0.6))
    record.apply_enrichment(title="t", summary="", tags=[], suggestions=[suggestion])
    record.accept_suggestion(suggestion.fingerprint, 99)
    assert record.find_suggestion(suggestion.fingerprint).accepted_reminder_id == 99
    assert record.known_reminder_ids() == [99]
    other = ReminderSuggestion.from_intent(_intent("别的", 0.6))
    record.apply_enrichment(title="t", summary="", tags=[], suggestions=[other])
    assert [s.title for s in record.reminder_suggestions] == ["看牙", "别的"]
    with pytest.raises(ReminderSuggestionNotFoundError):
        record.find_suggestion("nope")


def test_fingerprint_is_stable_across_timezones() -> None:
    from zoneinfo import ZoneInfo

    local = NOW.astimezone(ZoneInfo("Asia/Shanghai"))
    a = ReminderIntent("x", NOW, None, "", 1, "")
    b = ReminderIntent("x", local, None, "", 0.5, "其它证据")
    assert a.fingerprint() == b.fingerprint()


# -- 删除与不可变 ---------------------------------------------------------------


def test_delete_is_idempotent() -> None:
    record = text_record()
    record.delete(NOW)
    record.delete(NOW + timedelta(days=1))
    assert record.deleted_at == NOW
    assert record.is_deleted


def test_no_method_changes_original_content() -> None:
    record = text_record("原文 https://example.com/x")
    before = (record.raw_text, record.kind, record.source_url, record.file_id, record.captured_at)
    record.start_processing()
    record.mark_extracted("网页", ContentSource.WEB)
    record.apply_enrichment(title="t", summary="s", tags=["a"])
    record.edit(title="新标题", tags=["b"])
    record.record_reminders()
    record.mark_ready(NOW)
    record.delete(NOW)
    after = (record.raw_text, record.kind, record.source_url, record.file_id, record.captured_at)
    assert after == before
    public = {name for name in dir(Record) if not name.startswith("_")}
    assert not {n for n in public if n.startswith("set_") or n.startswith("change_")}
    assert {f.name for f in dataclasses.fields(Record)} >= {
        "raw_text",
        "kind",
        "source_url",
        "file_id",
    }


# -- 标签 ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("#Work", "work"),
        ("  ＃ＡＢＣ  ", "abc"),
        ("机器   学习", "机器 学习"),
        ("  ", None),
        ("#", None),
        ("一二三四五六七八九十一二三", None),
        ("一二三四五六七八九十一二", "一二三四五六七八九十一二"),
    ],
)
def test_normalize_tag(raw: str, expected: str | None) -> None:
    assert normalize_tag(raw) == expected


def test_normalize_tags_dedupes_and_limits_and_reuses_vocabulary() -> None:
    assert normalize_tags(["A", "a", "#a", "b", "c"], limit=2) == ["a", "b"]
    assert reuse_vocabulary(["读书", "work"], ["Work", "读书"]) == ["读书", "Work"]
