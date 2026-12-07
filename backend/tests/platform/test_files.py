"""文件存储与每日维护：保存、去重、超限中止、类型白名单、挂接、清理。"""

import hashlib
import os
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.files import (
    FileStorage,
    FileTooLargeError,
    StoredFileNotFoundError,
    UnsupportedMediaTypeError,
    detect_mime,
)
from cicada.platform.jobs import JobQueueWriter, JobStore
from cicada.platform.maintenance import Maintenance, MaintenanceResult
from tests.fakes import FakeClock

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"0" * 64
IMAGES = {"image/png", "image/jpeg"}


@pytest.fixture
def storage(settings: Settings, database: Database) -> FileStorage:
    files = FileStorage(settings.data_dir, database.session_factory)
    files.ensure_dirs()
    return files


async def chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


def tmp_files(storage: FileStorage) -> list[Path]:
    return [p for p in storage.tmp_dir.rglob("*") if p.is_file()]


def test_detect_mime() -> None:
    assert detect_mime(PNG) == "image/png"
    assert detect_mime(PDF) == "application/pdf"
    assert detect_mime(b"plain text") == "application/octet-stream"


async def test_save_stream_and_dedupe(storage: FileStorage) -> None:
    stored = await storage.save_stream(
        chunks(PNG[:10], PNG[10:]), original_name="a.png", max_bytes=1024, allowed_mimes=IMAGES
    )
    assert stored.mime == "image/png"
    assert stored.size == len(PNG)
    assert stored.sha256 == hashlib.sha256(PNG).hexdigest()
    assert stored.status == "pending"
    path = storage.path_of(stored)
    assert path.read_bytes() == PNG
    assert path.relative_to(storage.files_dir).parts == (
        stored.sha256[:2],
        stored.sha256[2:4],
        stored.sha256,
    )
    again = await storage.save_bytes(
        PNG, original_name="b.png", max_bytes=1024, allowed_mimes=IMAGES
    )
    assert again.id == stored.id
    assert again.original_name == "a.png"
    assert tmp_files(storage) == []
    assert await storage.get(stored.id) == stored


async def test_too_large_is_aborted_without_leftovers(
    storage: FileStorage, database: Database
) -> None:
    with pytest.raises(FileTooLargeError):
        await storage.save_stream(
            chunks(PNG, PNG), original_name=None, max_bytes=len(PNG) + 1, allowed_mimes=IMAGES
        )
    assert tmp_files(storage) == []
    async with database.session_factory() as session:
        assert (await session.execute(text("SELECT count(*) FROM files"))).scalar_one() == 0


async def test_unsupported_type_is_rejected(storage: FileStorage) -> None:
    with pytest.raises(UnsupportedMediaTypeError) as excinfo:
        await storage.save_bytes(PDF, original_name="x.pdf", max_bytes=1024, allowed_mimes=IMAGES)
    assert excinfo.value.mime == "application/pdf"
    assert tmp_files(storage) == []
    assert [p for p in storage.files_dir.rglob("*") if p.is_file()] == []


async def test_attach(storage: FileStorage, database: Database) -> None:
    stored = await storage.save_bytes(PNG, original_name=None, max_bytes=1024, allowed_mimes=IMAGES)
    async with database.transaction() as session:
        await storage.attach(session, stored.id)
    attached = await storage.get(stored.id)
    assert attached is not None
    assert attached.status == "attached"
    with pytest.raises(StoredFileNotFoundError):
        async with database.transaction() as session:
            await storage.attach(session, 999)


async def test_delete(storage: FileStorage) -> None:
    stored = await storage.save_bytes(PNG, original_name=None, max_bytes=1024, allowed_mimes=IMAGES)
    assert await storage.delete(stored.id)
    assert not storage.path_of(stored).exists()
    assert await storage.get(stored.id) is None
    assert not await storage.delete(stored.id)


def _age(path: Path, hours: float) -> None:
    old = time.time() - hours * 3600
    os.utime(path, (old, old))


async def test_maintenance_cleans_up(
    storage: FileStorage, database: Database, fake_clock: FakeClock
) -> None:
    pending = await storage.save_bytes(
        PNG, original_name=None, max_bytes=1024, allowed_mimes=IMAGES
    )
    attached = await storage.save_bytes(
        PNG + b"x", original_name=None, max_bytes=1024, allowed_mimes=IMAGES
    )
    async with database.transaction() as session:
        await storage.attach(session, attached.id)
        await session.execute(text("UPDATE files SET created_at = now() - interval '2 days'"))
    orphan = storage.files_dir / "ff" / "ee" / ("ffee" + "0" * 60)
    orphan.parent.mkdir(parents=True)
    orphan.write_bytes(b"orphan")
    _age(orphan, 30)
    fresh_orphan = storage.files_dir / "aa" / "bb" / ("aabb" + "0" * 60)
    fresh_orphan.parent.mkdir(parents=True)
    fresh_orphan.write_bytes(b"new")
    old_tmp = storage.tmp_dir / "old.part"
    old_tmp.write_bytes(b"tmp")
    _age(old_tmp, 25)
    new_tmp = storage.temp_path(".part")
    new_tmp.write_bytes(b"tmp")

    queue = JobQueueWriter(database.session_factory)
    old_done = await queue.enqueue("records.process", {})
    old_failed = await queue.enqueue("records.process", {})
    recent_done = await queue.enqueue("records.process", {})
    async with database.transaction() as session:
        await session.execute(
            text(
                "UPDATE jobs SET status = 'succeeded', finished_at = now() - interval '8 days' "
                "WHERE id = :id"
            ),
            {"id": old_done},
        )
        await session.execute(
            text(
                "UPDATE jobs SET status = 'failed', finished_at = now() - interval '8 days' "
                "WHERE id = :id"
            ),
            {"id": old_failed},
        )
        await session.execute(
            text("UPDATE jobs SET status = 'succeeded', finished_at = now() WHERE id = :id"),
            {"id": recent_done},
        )

    extra_calls: list[str] = []

    async def extra_step() -> MaintenanceResult:
        extra_calls.append("called")
        return MaintenanceResult("records_deleted_files", rows=0)

    async def broken_step() -> MaintenanceResult:
        raise RuntimeError("坏了")

    maintenance = Maintenance(
        database.session_factory,
        storage,
        clock=fake_clock,
        file_pending_ttl=timedelta(hours=24),
        steps=[broken_step, extra_step],
    )
    fake_clock.set(datetime.now(UTC))
    results = {r.name: r for r in await maintenance.run()}

    assert results["pending_files"].rows == 1
    assert results["pending_files"].bytes == len(PNG)
    assert await storage.get(pending.id) is None
    assert not storage.path_of(pending).exists()
    assert await storage.get(attached.id) is not None
    assert storage.path_of(attached).exists()
    assert not orphan.exists()
    assert fresh_orphan.exists()  # 不到 24 小时的无主文件可能是正在写入的，保留
    assert results["orphan_files"].rows == 1
    assert not old_tmp.exists()
    assert new_tmp.exists()
    assert results["old_jobs"].rows == 1
    assert {j.id for j in await JobStore(database.session_factory).list_jobs()} == {
        old_failed,
        recent_done,
    }
    assert results["old_events"].detail == "永久保留"
    assert extra_calls == ["called"]
    assert "records_deleted_files" in results


async def test_maintenance_keeps_recent_files(
    storage: FileStorage, database: Database, fake_clock: FakeClock
) -> None:
    fresh = storage.files_dir / "aa" / "bb" / ("aabb" + "1" * 60)
    fresh.parent.mkdir(parents=True)
    fresh.write_bytes(b"new")
    tmp = storage.temp_path()
    tmp.write_bytes(b"x")
    maintenance = Maintenance(
        database.session_factory,
        storage,
        clock=fake_clock,
        file_pending_ttl=timedelta(hours=24),
        events_retention_days=30,
    )
    fake_clock.set(fake_clock.now().replace(year=1999))
    results = {r.name: r for r in await maintenance.run()}
    assert fresh.exists()
    assert tmp.exists()
    assert results["old_events"].rows == 0
