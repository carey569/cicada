"""每日维护（删除 30 天后清理记录和文件）、任务最终失败回调、未分类异常、只存文件的格式。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.jobs import JobContext
from cicada.records.adapters.db.uow import RecordsUnitOfWork
from cicada.records.adapters.files import StorageFileStore
from cicada.records.app.config import RecordsConfig
from cicada.records.app.extraction import ContentExtractor
from cicada.records.app.purge_deleted import PurgeDeletedRecords
from cicada.records.domain.model import FileInfo, Record
from tests.fakes import FakeClock
from tests.records.support import RECORDS, RecordsHarness, enrichment, make_jpeg, records_app


async def backdate_deletion(h: RecordsHarness, record_id: str, days: int) -> None:
    async with h.runtime.database.transaction() as session:
        await session.execute(
            text(
                "UPDATE records SET deleted_at = now() - make_interval(days => :days) WHERE id = :id"
            ),
            {"days": days, "id": int(record_id)},
        )


async def test_purge_deleted_records_after_retention(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        shared = make_jpeg()
        old = (await h.upload("old.jpg", shared, "image/jpeg"))["data"]
        recent = (await h.upload("recent.jpg", make_jpeg(80, 60), "image/jpeg"))["data"]
        text_record = await h.create("文字记录")
        for record in (old, recent, text_record):
            assert (await h.client.delete(f"{RECORDS}/{record['id']}")).status_code == 200
        await backdate_deletion(h, old["id"], 31)
        await backdate_deletion(h, text_record["id"], 40)
        await backdate_deletion(h, recent["id"], 5)
        async with h.runtime.database.transaction() as session:
            file_id = (
                await session.execute(
                    text("SELECT file_id FROM records WHERE id = :id"), {"id": int(old["id"])}
                )
            ).scalar_one()
        results = await h.runtime.maintenance.run()
        step = next(r for r in results if r.name == "records.deleted")
        assert step.rows == 2
        async with h.runtime.database.transaction() as session:
            left = (
                (await session.execute(text("SELECT id FROM records ORDER BY id"))).scalars().all()
            )
            files = (
                (await session.execute(text("SELECT id FROM files ORDER BY id"))).scalars().all()
            )
        assert left == [int(recent["id"])]
        assert file_id not in files
        assert len(files) == 1
        path_count = sum(1 for p in (settings.data_dir / "files").rglob("*") if p.is_file())
        assert path_count == 1


async def test_purge_keeps_file_still_referenced(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        shared = make_jpeg()
        first = (await h.upload("a.jpg", shared, "image/jpeg"))["data"]
        assert (await h.client.delete(f"{RECORDS}/{first['id']}")).status_code == 200
        second = (await h.upload("b.jpg", shared, "image/jpeg"))["data"]
        assert second["id"] != first["id"]
        await backdate_deletion(h, first["id"], 31)
        files = StorageFileStore(h.runtime.files)
        later = FakeClock(datetime.now(UTC) + timedelta(seconds=1))

        def uow() -> RecordsUnitOfWork:
            return RecordsUnitOfWork(h.runtime.database.session_factory, h.runtime.files)

        result = await PurgeDeletedRecords(uow, files, later, RecordsConfig())()
        assert (result.records, result.files) == (1, 0)
        response = await h.client.get(f"{RECORDS}/{second['id']}/file")
        assert response.content == shared


async def test_final_failure_callback_marks_record_failed(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        created = await h.create("会超时的记录")
        handler = h.runtime.job_handlers().get("records.process")
        assert handler is not None
        assert handler.on_final_failure is not None
        job = JobContext(1, "records.process", {"record_id": created["id"]}, 5, 5)
        await handler.on_final_failure(job, TimeoutError("执行超时"))
        record = await h.get(created["id"])
        assert record["status"] == "failed"
        assert record["error"]["code"] == "RECORD_PROCESSING_FAILED"
        assert record["retryable"] is True
        # 再重试一次就好了
        assert (await h.client.post(f"{RECORDS}/{created['id']}/retry")).status_code == 200
        h.chat.script([enrichment("好了")])
        assert await h.run_jobs() == []
        assert (await h.get(created["id"]))["status"] == "ready"


async def test_unclassified_error_goes_back_to_pending_then_fails(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        created = await h.create("意外")
        h.chat.script([RuntimeError("意外的 bug")])
        error = await h.process(created["id"], attempt=1)
        assert isinstance(error, RuntimeError)
        record = await h.get(created["id"])
        assert record["status"] == "pending"
        assert record["error"]["message"].startswith("RuntimeError")
        h.chat.script([RuntimeError("还是 bug")])
        assert isinstance(await h.process(created["id"], attempt=5), RuntimeError)
        assert (await h.get(created["id"]))["status"] == "failed"


async def test_bad_job_payload_is_permanent(settings: Settings, database: Database) -> None:
    from cicada.platform.jobs import PermanentJobError

    async with records_app(settings) as h:
        handler = h.runtime.job_handlers().get("records.process")
        assert handler is not None
        for payload in ({"record_id": "abc"}, {}, {"record_id": "0"}):
            try:
                await handler.run(JobContext(1, "records.process", payload, 1, 5))
            except PermanentJobError:
                continue
            raise AssertionError(f"应当拒绝 {payload}")
        reindex = h.runtime.job_handlers().get("records.reindex")
        assert reindex is not None
        try:
            await reindex.run(JobContext(1, "records.reindex", {"mode": "x"}, 1, 5))
        except PermanentJobError:
            pass
        else:
            raise AssertionError("应当拒绝不合法的 reindex 载荷")


class _NoFiles:
    async def read(self, file_id: int) -> bytes:
        return b"PK\x03\x04"


async def test_unsupported_format_is_stored_only(tmp_path: Path) -> None:
    extractor = ContentExtractor(
        files=_NoFiles(),  # type: ignore[arg-type]  # 只用到 read
        transcoder=None,  # type: ignore[arg-type]
        transcriber=None,  # type: ignore[arg-type]
        fetcher=None,  # type: ignore[arg-type]
        images=None,  # type: ignore[arg-type]
        documents=None,  # type: ignore[arg-type]
        config=RecordsConfig(),
    )
    record = Record.capture_file(
        1, FileInfo("归档.zip", "application/zip", 4), caption="", captured_at=datetime.now(UTC)
    )
    record.id = 1
    extraction = await extractor.extract(record, final_attempt=False)
    assert extraction.content == ""
    assert extraction.warnings == ["extraction_unsupported"]
