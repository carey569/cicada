"""健康检查、系统状态、迁移版本比较。"""

from pathlib import Path

import pytest
from sqlalchemy import text

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.migrations import (
    SchemaVersionMismatchError,
    check_schema_version,
    compare_schema,
    script_heads,
)
from cicada.platform.settings_store import SettingsStore
from tests.conftest import ClientFactory


async def test_live(client_factory: ClientFactory) -> None:
    async with client_factory([]) as client:
        response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json()["code"] == "OK"
    assert response.json()["data"] == {"status": "ok"}
    assert response.json()["requestId"]


async def test_ready(client_factory: ClientFactory, settings: Settings) -> None:
    async with client_factory([]) as client:
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    expected_schema = "ok" if settings.schema_check else "skipped"
    assert response.json()["data"] == {
        "status": "ok",
        "database": "ok",
        "schemaVersion": expected_schema,
    }


async def test_ready_is_503_when_database_is_down(
    client_factory: ClientFactory, settings: Settings
) -> None:
    broken = settings.model_copy(
        update={
            "database_url": "postgresql+asyncpg://cicada:cicada@127.0.0.1:1/nowhere",
            "schema_check": False,
        }
    )
    async with client_factory([], settings_override=broken) as client:
        live = await client.get("/api/v1/health/live")
        ready = await client.get("/api/v1/health/ready")
    assert live.status_code == 200
    assert ready.status_code == 503
    assert ready.json()["code"] == "UNAVAILABLE"
    assert ready.json()["data"]["database"] == "error"


async def test_system_status(client_factory: ClientFactory, database: Database) -> None:
    await SettingsStore(database.session_factory).set(
        "platform.backup.last_success_at",
        {"at": "2026-12-07T19:00:03+00:00", "file": "b.tar", "bytes": 1},
    )
    async with client_factory([]) as client:
        response = await client.get("/api/v1/system/status")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["worker"] == {"online": False}
    assert data["jobs"] == {"queued": 0, "running": 0, "failed": 0, "oldestQueuedAgeSeconds": 0}
    assert data["lastBackupAt"] == "2026-12-07T19:00:03Z"
    assert data["storage"]["freeBytes"] > 0
    assert data["version"]["app"] == "0.1.0"
    assert data["version"]["schema"]


def test_compare_schema_states() -> None:
    heads = script_heads(Path("alembic.ini"))
    assert compare_schema(heads).state == "ok"
    assert compare_schema(frozenset()).state == "behind"
    ahead = compare_schema(heads | {"9999_from_newer_code"})
    assert ahead.state == "ahead"
    assert ahead.unknown == frozenset({"9999_from_newer_code"})


async def test_check_schema_version(database: Database, settings: Settings) -> None:
    if not settings.schema_check:
        pytest.skip("只升级了部分迁移")
    await check_schema_version(database)
    async with database.transaction() as session:
        versions = [
            str(r.version_num)
            for r in await session.execute(text("SELECT version_num FROM alembic_version"))
        ]
        # 迁移有多个分支时 alembic_version 有多行，所以先清空再写入一个更新的版本
        await session.execute(text("DELETE FROM alembic_version"))
        await session.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('9999_newer')")
        )
    try:
        await check_schema_version(database)  # 领先于代码：只告警
        async with database.transaction() as session:
            await session.execute(text("DELETE FROM alembic_version"))
        with pytest.raises(SchemaVersionMismatchError):
            await check_schema_version(database)
    finally:
        async with database.transaction() as session:
            await session.execute(text("DELETE FROM alembic_version"))
            for version in versions:
                await session.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": version}
                )
