"""命令行：``cicada set-password`` 通过 ExportRegistry 找到 identity 的 ``cli.set_password``；
``cli.revoke_sessions`` 导出。

``cicada/cli.py`` 内部用 ``asyncio.run``，所以命令行测试是同步的，查库放在独立线程的事件循环里。
"""

import asyncio
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from cicada.cli import app
from cicada.identity.adapters.db.uow import IdentityUnitOfWork
from cicada.identity.domain.model import Credential
from cicada.platform.config import Settings
from cicada.platform.db import Database
from tests.conftest import TEST_PUBLIC_ORIGIN, truncate_all
from tests.identity.support import (
    CSRF_HEADERS,
    GOOD_PASSWORD,
    app_client,
    identity_builder,
    set_password,
)

runner = CliRunner()


def run_async[T](factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, factory()).result()


def load_credential(url: str) -> Credential:
    async def load() -> Credential:
        db = Database(url)
        try:
            async with IdentityUnitOfWork(db.session_factory) as uow:
                return await uow.credentials.load()
        finally:
            await db.dispose()

    return run_async(load)


@pytest.fixture
def cli_env(database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.chdir(Path(__file__).resolve().parents[2])
    monkeypatch.setenv("CICADA_DATABASE_URL", database_url)
    monkeypatch.setenv("CICADA_PUBLIC_ORIGIN", TEST_PUBLIC_ORIGIN)
    monkeypatch.setenv("CICADA_ENV", "dev")
    monkeypatch.setenv("CICADA_DATA_DIR", str(tmp_path / "data"))
    # 集成前 MODULE_BUILDERS 里还没有 identity：测试里临时登记
    monkeypatch.setattr("cicada.bootstrap.MODULE_BUILDERS", [identity_builder()])

    async def clean() -> None:
        db = Database(database_url)
        try:
            await truncate_all(db)
        finally:
            await db.dispose()

    run_async(clean)
    return database_url


def test_set_password_from_stdin(cli_env: str) -> None:
    result = runner.invoke(app, ["set-password", "--stdin"], input=f"{GOOD_PASSWORD}\n")
    assert result.exit_code == 0, result.output
    assert "已设置密码" in result.output
    assert GOOD_PASSWORD not in result.output
    credential = load_credential(cli_env)
    assert credential.password_hash is not None
    assert credential.password_hash.startswith("$argon2id$")
    assert credential.session_epoch == 1

    weak = runner.invoke(app, ["set-password", "--stdin"], input="short\n")
    assert weak.exit_code == 1
    assert "密码长度" in weak.output
    assert load_credential(cli_env).session_epoch == 1


def test_set_password_interactive(cli_env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def prompts(*answers: str) -> Callable[[str], str]:
        queue: Iterator[str] = iter(answers)
        return lambda _prompt="": next(queue)

    monkeypatch.setattr("cicada.cli.getpass.getpass", prompts(GOOD_PASSWORD, "different one!!"))
    mismatch = runner.invoke(app, ["set-password"])
    assert mismatch.exit_code == 1
    assert "不一致" in mismatch.output
    assert load_credential(cli_env).password_hash is None

    monkeypatch.setattr("cicada.cli.getpass.getpass", prompts(GOOD_PASSWORD, GOOD_PASSWORD))
    ok = runner.invoke(app, ["set-password"])
    assert ok.exit_code == 0, ok.output
    assert load_credential(cli_env).session_epoch == 1


async def test_revoke_sessions_export(settings: Settings, database: Database) -> None:
    async with app_client(settings, [identity_builder()]) as (application, client):
        await set_password(application)
        response = await client.post(
            "/api/v1/auth/login", json={"password": GOOD_PASSWORD}, headers=CSRF_HEADERS
        )
        assert response.status_code == 200
        assert (await client.get("/api/v1/auth/me")).status_code == 200
        revoke = application.state.runtime.exports.get("identity", "cli.revoke_sessions")
        report = await revoke()
        assert report.ok
        assert (await client.get("/api/v1/auth/me")).status_code == 401
