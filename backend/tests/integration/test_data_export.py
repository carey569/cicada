"""数据导出接口：重新校验密码、汇总各模块的 data_export.dump、zip 下载。"""

import io
import json
import zipfile

from cicada.modules import MODULE_BUILDERS
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.modules import ModuleBuilder
from tests.fakes import FakeClock
from tests.identity.support import (
    CSRF_HEADERS,
    GOOD_PASSWORD,
    app_client,
    identity_builder,
    login_headers,
    set_password,
)


def _builders(clock: FakeClock) -> list[ModuleBuilder]:
    """全部模块，identity 换成低成本 argon2 的测试版本。"""
    from cicada.identity.module import build as real_identity

    return [identity_builder(clock) if b is real_identity else b for b in MODULE_BUILDERS]


async def test_export_requires_password_and_returns_zip(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    async with app_client(settings, _builders(fake_clock)) as (app, client):
        await set_password(app)
        login = await client.post(
            "/api/v1/auth/login", json={"password": GOOD_PASSWORD}, headers=login_headers()
        )
        assert login.status_code == 200, login.text
        created = await client.post(
            "/api/v1/reminders",
            json={"title": "给妈妈打电话", "fireAt": "2030-01-01T19:00:00+08:00"},
            headers=CSRF_HEADERS,
        )
        assert created.status_code in (200, 201), created.text

        wrong = await client.post(
            "/api/v1/exports", json={"password": "wrong password!"}, headers=CSRF_HEADERS
        )
        assert wrong.status_code == 401
        assert wrong.json()["code"] == "LOGIN_FAILED"

        response = await client.post(
            "/api/v1/exports", json={"password": GOOD_PASSWORD}, headers=CSRF_HEADERS
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/zip"
        assert "attachment" in response.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = set(archive.namelist())
            manifest = json.loads(archive.read("manifest.json"))
            reminders = json.loads(archive.read("reminders/reminders.json"))
        assert "reminders/reminders.md" in names
        assert manifest["modules"]["reminders"] == 2
        assert [r["title"] for r in reminders] == ["给妈妈打电话"]
        # 临时 zip 在下载完成后删除
        assert not list((settings.data_dir / "tmp").glob("export-*.zip"))


async def test_export_requires_login(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    async with app_client(settings, _builders(fake_clock)) as (_, client):
        response = await client.post(
            "/api/v1/exports", json={"password": GOOD_PASSWORD}, headers=CSRF_HEADERS
        )
        assert response.status_code == 401
