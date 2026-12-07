"""命令行：错误码表、任务管理、备份状态、健康检查、由模块实现的命令。

命令内部用 ``asyncio.run``，所以这些测试都是同步的，数据准备放在独立线程的事件循环里。
"""

import asyncio
import json
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from cicada.cli import app
from cicada.platform.db import Database
from cicada.platform.jobs import JobQueueWriter
from cicada.platform.settings_store import SettingsStore
from tests.conftest import TEST_PUBLIC_ORIGIN, migration_targets, truncate_all

runner = CliRunner()


def run_async[T](factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, factory()).result()


@pytest.fixture
def cli_env(database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.chdir(Path(__file__).resolve().parents[2])
    monkeypatch.setenv("CICADA_DATABASE_URL", database_url)
    monkeypatch.setenv("CICADA_PUBLIC_ORIGIN", TEST_PUBLIC_ORIGIN)
    monkeypatch.setenv("CICADA_ENV", "dev")
    monkeypatch.setenv("CICADA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CICADA_MODELS_CONFIG", "config/models.fake.yaml")

    async def clean() -> None:
        db = Database(database_url)
        try:
            await truncate_all(db)
        finally:
            await db.dispose()

    run_async(clean)
    return database_url


def test_error_codes_json(cli_env: str) -> None:
    result = runner.invoke(app, ["error-codes", "--format", "json"])
    assert result.exit_code == 0, result.output
    codes = {item["code"]: item["status"] for item in json.loads(result.output)}
    assert codes["INVALID_ARGUMENT"] == 400
    assert codes["UNAVAILABLE"] == 503


def test_jobs_commands(cli_env: str) -> None:
    async def seed() -> int | None:
        db = Database(cli_env)
        try:
            return await JobQueueWriter(db.session_factory).enqueue("records.process", {})
        finally:
            await db.dispose()

    job_id = run_async(seed)
    listed = runner.invoke(app, ["jobs", "list", "--status", "queued"])
    assert listed.exit_code == 0, listed.output
    assert "records.process" in listed.output
    cancelled = runner.invoke(app, ["jobs", "cancel", str(job_id)])
    assert cancelled.exit_code == 0, cancelled.output
    again = runner.invoke(app, ["jobs", "cancel", str(job_id)])
    assert again.exit_code == 1
    retry = runner.invoke(app, ["jobs", "retry", "--all-failed"])
    assert retry.exit_code == 0
    assert "没有失败的任务" in retry.output
    bad = runner.invoke(app, ["jobs", "retry"])
    assert bad.exit_code == 1


def test_backup_status_record(cli_env: str) -> None:
    result = runner.invoke(app, ["backup-status", "record", "--file", "b.tar.age", "--bytes", "42"])
    assert result.exit_code == 0, result.output

    async def read() -> object:
        db = Database(cli_env)
        try:
            return await SettingsStore(db.session_factory).get("platform.backup.last_success_at")
        finally:
            await db.dispose()

    value = run_async(read)
    assert isinstance(value, dict)
    assert value["file"] == "b.tar.age"
    assert value["bytes"] == 42


def test_healthcheck(cli_env: str) -> None:
    worker = runner.invoke(app, ["healthcheck", "--worker"])
    assert worker.exit_code == 1
    assert "不在线" in worker.output
    api = runner.invoke(app, ["healthcheck", "--api", "http://127.0.0.1:1"])
    assert api.exit_code == 1
    neither = runner.invoke(app, ["healthcheck"])
    assert neither.exit_code == 2


def test_module_extension_commands_are_registered(cli_env: str) -> None:
    """全部领域模块都已接入：扩展命令能找到各自模块导出的实现。"""
    result = runner.invoke(app, ["reindex", "--tokens"])
    assert result.exit_code == 0, result.output
    assert "还没有接入" not in result.output


def test_maintenance_command(cli_env: str) -> None:
    result = runner.invoke(app, ["maintenance"])
    assert result.exit_code == 0, result.output
    assert "pending_files" in result.output


def test_migrate_is_idempotent(cli_env: str) -> None:
    if migration_targets() is not None:
        pytest.skip("只升级了部分迁移，不能执行 upgrade heads")
    result = runner.invoke(app, ["migrate"])
    assert result.exit_code == 0, result.output
    assert "迁移完成" in result.output
