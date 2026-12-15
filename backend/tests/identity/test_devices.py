"""设备令牌：签发、权限范围、撤销、所有设备下线和 30 天没用后失效、最后使用时间、同步停了的提醒。

接口测试需要数据库。
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from cicada.identity.domain.devices import (
    DeviceScope,
    DeviceToken,
    clean_name,
    hash_token,
)
from cicada.identity.domain.errors import InvalidDeviceNameError
from cicada.identity.module import ALERT_IDLE_DEVICES_JOB, build_identity
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.jobs import JobContext
from cicada.platform.modules import BuildContext, DomainModule, ModuleBuilder
from tests.fakes import FakeClock
from tests.identity.support import (
    CSRF_HEADERS,
    GOOD_PASSWORD,
    app_client,
    fast_argon2,
    identity_builder,
    identity_config,
    login_headers,
    set_password,
)
from tests.records.support import records_test_builder

DEVICES = "/api/v1/devices"
LOOKUP = "/api/v1/photo-sync/lookup"
T0 = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


# -- 领域 ------------------------------------------------------------------------------


def test_device_token_rules() -> None:
    device = DeviceToken.issue("  Carey 的\tiPhone ", "cdt_x", DeviceScope.PHOTO_SYNC, 3, T0)
    assert device.name == "Carey 的 iPhone"
    assert device.token_hash == hash_token("cdt_x") != "cdt_x"
    assert device.allows(DeviceScope.PHOTO_SYNC, 3, T0)
    assert not device.allows(DeviceScope.APP, 3, T0)  # 只能同步照片
    assert not device.allows(DeviceScope.PHOTO_SYNC, 4, T0)  # 所有设备下线过
    assert device.touch(T0)
    assert not device.touch(T0 + timedelta(minutes=59))
    assert device.touch(T0 + timedelta(hours=1))
    assert device.allows(DeviceScope.PHOTO_SYNC, 3, T0 + timedelta(days=30, minutes=59))
    assert not device.allows(DeviceScope.PHOTO_SYNC, 3, T0 + timedelta(days=30, hours=1))
    device.revoke(T0)
    device.revoke(T0 + timedelta(days=1))
    assert device.revoked_at == T0
    assert not device.is_active(3)
    for bad in ("", "   ", "x" * 65):
        with pytest.raises(InvalidDeviceNameError):
            clean_name(bad)


def test_idle_alert_rules() -> None:
    device = DeviceToken.issue("iPhone", "cdt_x", DeviceScope.PHOTO_SYNC, 0, T0)
    assert not device.needs_idle_alert(T0 + timedelta(days=2, hours=23), 0)
    assert device.needs_idle_alert(T0 + timedelta(days=3), 0)  # 一直没用过：从签发算
    device.mark_idle_alerted(T0 + timedelta(days=3))
    assert not device.needs_idle_alert(T0 + timedelta(days=5), 0)
    assert device.needs_idle_alert(T0 + timedelta(days=6), 0)  # 还停着：3 天后再提醒
    assert device.idle_days(T0 + timedelta(days=6, hours=5)) == 6

    device.touch(T0 + timedelta(days=7))  # 只是用了别的接口：还算停着
    assert device.needs_idle_alert(T0 + timedelta(days=9), 0)
    device.touch(T0 + timedelta(days=7, hours=1), photo_sync=True)  # 恢复了
    assert not device.needs_idle_alert(T0 + timedelta(days=9), 0)
    assert device.needs_idle_alert(T0 + timedelta(days=10, hours=1), 0)  # 又停了 3 天：马上提醒
    assert not device.needs_idle_alert(T0 + timedelta(days=10, hours=1), 1)  # 所有设备下线过
    device.revoke(T0 + timedelta(days=10))
    assert not device.needs_idle_alert(T0 + timedelta(days=20), 0)


def test_app_scope_and_photo_sync_switch() -> None:
    app = DeviceToken.issue("iPhone", "cdt_x", DeviceScope.APP, 0, T0)
    assert app.allows(DeviceScope.APP, 0, T0)
    assert app.allows(DeviceScope.PHOTO_SYNC, 0, T0)  # App 令牌也能同步照片
    assert not app.photo_sync_enabled
    assert not app.needs_idle_alert(T0 + timedelta(days=10), 0)  # 没开自动同步：不提醒

    app.set_photo_sync(True, T0 + timedelta(days=10))  # 从打开的时候算
    assert app.photo_sync_seen_at == T0 + timedelta(days=10)
    assert not app.needs_idle_alert(T0 + timedelta(days=12), 0)
    app.touch(T0 + timedelta(days=12))  # App 还在用，但没同步
    assert app.needs_idle_alert(T0 + timedelta(days=13), 0)
    app.set_photo_sync(False, T0 + timedelta(days=13))
    assert not app.needs_idle_alert(T0 + timedelta(days=13), 0)

    sync_only = DeviceToken.issue("iPhone", "cdt_y", DeviceScope.PHOTO_SYNC, 0, T0)
    assert sync_only.photo_sync_enabled  # 旧版同步 App：一签发就算开着


# -- 接口 ------------------------------------------------------------------------------


async def issue(
    client: httpx.AsyncClient, password: str = GOOD_PASSWORD, name: str = "Carey 的 iPhone"
) -> httpx.Response:
    return await client.post(
        DEVICES, json={"password": password, "name": name}, headers=CSRF_HEADERS
    )


def bearer(token: str) -> dict[str, str]:
    return {**CSRF_HEADERS, "Authorization": f"Bearer {token}"}


async def web_login(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login", json={"password": GOOD_PASSWORD}, headers=login_headers()
    )
    assert response.status_code == 200, response.text


async def test_issue_and_use_device_token(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    builders = [identity_builder(fake_clock), records_test_builder()]
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        assert (await issue(client, password="wrong")).json()["code"] == "LOGIN_FAILED"
        bad_name = await issue(client, name=" ")
        assert bad_name.status_code == 400
        assert bad_name.json()["code"] == "INVALID_ARGUMENT"

        response = await issue(client)
        assert response.status_code == 201, response.text
        data = response.json()["data"]
        token = data["token"]
        assert token.startswith("cdt_")
        assert data["name"] == "Carey 的 iPhone"
        assert data["scope"] == "photo_sync"
        assert "set-cookie" not in response.headers  # 设备登录不下发网页会话

        ok = await client.post(LOOKUP, json={"keys": []}, headers=bearer(token))
        assert ok.status_code == 200, ok.text
        # 同步接口不认 Cookie、不认错的令牌；设备令牌也进不了别的接口
        assert (
            await client.post(LOOKUP, json={"keys": []}, headers=CSRF_HEADERS)
        ).status_code == 401
        wrong = await client.post(LOOKUP, json={"keys": []}, headers=bearer("cdt_nope"))
        assert wrong.status_code == 401
        assert wrong.json()["code"] == "UNAUTHENTICATED"
        assert (await client.get("/api/v1/records", headers=bearer(token))).status_code == 401
        assert (await client.get(DEVICES, headers=bearer(token))).status_code == 401
        # 写请求同样要带 CSRF 头
        no_csrf = await client.post(
            LOOKUP, json={"keys": []}, headers={"Authorization": f"Bearer {token}"}
        )
        assert no_csrf.status_code == 403

        async with database.transaction() as session:
            stored = (await session.execute(text("SELECT token_hash FROM device_tokens"))).one()
        assert stored.token_hash == hash_token(token)


async def test_list_revoke_and_logout_all_devices(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    builders = [identity_builder(fake_clock), records_test_builder()]
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        first = (await issue(client, name="iPhone")).json()["data"]
        second = (await issue(client, name="iPad")).json()["data"]
        fake_clock.advance(timedelta(hours=2))
        assert (
            await client.post(LOOKUP, json={"keys": []}, headers=bearer(first["token"]))
        ).status_code == 200

        assert (await client.get(DEVICES)).status_code == 401  # 列表要网页登录
        await web_login(client)
        items = (await client.get(DEVICES)).json()["data"]["items"]
        assert [d["name"] for d in items] == ["iPad", "iPhone"]
        assert items[1]["lastUsedAt"] == "2026-12-07T04:00:00Z"
        assert items[0]["lastUsedAt"] is None
        assert "token" not in items[0]

        revoked = await client.delete(f"{DEVICES}/{first['id']}", headers=CSRF_HEADERS)
        assert revoked.status_code == 200
        again = await client.delete(f"{DEVICES}/{first['id']}", headers=CSRF_HEADERS)
        assert again.json()["code"] == "DEVICE_NOT_FOUND"
        assert (
            await client.post(LOOKUP, json={"keys": []}, headers=bearer(first["token"]))
        ).status_code == 401
        assert [d["name"] for d in (await client.get(DEVICES)).json()["data"]["items"]] == ["iPad"]

        # 「退出所有设备」：设备令牌一起失效
        out = await client.post(
            "/api/v1/auth/logout", json={"allDevices": True}, headers=CSRF_HEADERS
        )
        assert out.status_code == 200
        assert (
            await client.post(LOOKUP, json={"keys": []}, headers=bearer(second["token"]))
        ).status_code == 401
        await web_login(client)
        assert (await client.get(DEVICES)).json()["data"]["items"] == []


class FakeAlerts:
    """记录推送；``deliver`` 为 False 时模拟一台都没送达。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.deliver = True

    async def send(self, *, title: str, body: str) -> bool:
        if self.deliver:
            self.sent.append((title, body))
        return self.deliver


def identity_with_alerts(clock: FakeClock, alerts: FakeAlerts) -> ModuleBuilder:
    def build(ctx: BuildContext) -> DomainModule:
        return build_identity(
            ctx, identity_config(), hasher=fast_argon2(), clock=clock, alerts=alerts
        )

    return build


async def test_idle_devices_get_push_alerts(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    alerts = FakeAlerts()
    builders = [identity_with_alerts(fake_clock, alerts), records_test_builder()]
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        handler = app.state.runtime.job_handlers().get(ALERT_IDLE_DEVICES_JOB)
        assert handler is not None

        async def run_check() -> None:
            await handler.run(JobContext(0, ALERT_IDLE_DEVICES_JOB, {}, 1, 3))

        phone = (await issue(client, name="iPhone")).json()["data"]
        ipad = (await issue(client, name="iPad")).json()["data"]
        fake_clock.advance(timedelta(days=2))
        await client.post(LOOKUP, json={"keys": []}, headers=bearer(phone["token"]))
        await web_login(client)
        await client.delete(f"{DEVICES}/{ipad['id']}", headers=CSRF_HEADERS)  # 撤销的不提醒

        fake_clock.advance(timedelta(days=2, hours=23))
        await run_check()
        assert alerts.sent == []

        fake_clock.advance(timedelta(hours=1))  # iPhone 已经 3 天没联系
        alerts.deliver = False
        await run_check()
        assert alerts.sent == []  # 没送达：不记提醒时间，下次再试
        alerts.deliver = True
        await run_check()
        assert len(alerts.sent) == 1
        title, body = alerts.sent[0]
        assert title == "Cicada 同步停了"
        assert "「iPhone」已经 3 天没有同步照片" in body
        await run_check()
        assert len(alerts.sent) == 1  # 同一次停下来不重复提醒

        fake_clock.advance(timedelta(days=3))
        await run_check()
        assert len(alerts.sent) == 2  # 还停着：3 天后再提醒一次

        async with database.transaction() as session:
            events = (
                await session.execute(
                    text("SELECT count(*) FROM events WHERE type = 'identity.device.idle_alerted'")
                )
            ).scalar()
        assert events == 2


async def issue_app(client: httpx.AsyncClient, name: str = "Carey 的 iPhone") -> dict[str, str]:
    response = await client.post(
        DEVICES,
        json={"password": GOOD_PASSWORD, "name": name, "scope": "app"},
        headers=CSRF_HEADERS,
    )
    assert response.status_code == 201, response.text
    data: dict[str, str] = response.json()["data"]
    return data


async def test_app_token_reaches_every_api(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    builders = [identity_builder(fake_clock), records_test_builder()]
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        bad_scope = await client.post(
            DEVICES,
            json={"password": GOOD_PASSWORD, "name": "x", "scope": "admin"},
            headers=CSRF_HEADERS,
        )
        assert bad_scope.json()["code"] == "INVALID_ARGUMENT"

        phone = await issue_app(client)
        assert phone["scope"] == "app"
        assert phone["photoSyncEnabled"] is False
        other = await issue(client, name="旧 iPhone")
        token = phone["token"]

        assert (await client.get("/api/v1/records", headers=bearer(token))).status_code == 200
        lookup = await client.post(LOOKUP, json={"keys": []}, headers=bearer(token))
        assert lookup.status_code == 200
        me = (await client.get("/api/v1/auth/me", headers=bearer(token))).json()["data"]
        assert me["authenticated"] is True
        assert me["expiresAt"] is None
        assert me["timezone"]
        # 错的令牌不会退回去认 Cookie
        await web_login(client)
        assert (await client.get("/api/v1/records", headers=bearer("cdt_nope"))).status_code == 401
        assert (await client.get("/api/v1/records")).status_code == 200

        items = (await client.get(DEVICES, headers=bearer(token))).json()["data"]["items"]
        current = {d["name"]: d["current"] for d in items}
        assert current == {"Carey 的 iPhone": True, "旧 iPhone": False}
        assert all(
            d["current"] is False for d in (await client.get(DEVICES)).json()["data"]["items"]
        )

        patched = await client.patch(
            f"{DEVICES}/current", json={"photoSyncEnabled": True}, headers=bearer(token)
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["data"]["photoSyncEnabled"] is True
        assert patched.json()["data"]["photoSyncSeenAt"] == "2026-12-07T02:00:00Z"
        by_cookie = await client.patch(
            f"{DEVICES}/current", json={"photoSyncEnabled": True}, headers=CSRF_HEADERS
        )
        assert by_cookie.json()["code"] == "DEVICE_NOT_FOUND"
        assert other.json()["data"]["photoSyncEnabled"] is True

        out = await client.post("/api/v1/auth/logout", json={}, headers=bearer(token))
        assert out.status_code == 200, out.text
        assert (await client.get("/api/v1/records", headers=bearer(token))).status_code == 401
        names = [d["name"] for d in (await client.get(DEVICES)).json()["data"]["items"]]
        assert names == ["旧 iPhone"]
        assert (await client.get("/api/v1/records")).status_code == 200  # 网页会话不受影响


async def test_token_expires_after_30_days_unused(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    builders = [identity_builder(fake_clock), records_test_builder()]
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        token = (await issue_app(client))["token"]
        fake_clock.advance(timedelta(days=29))
        assert (await client.get("/api/v1/records", headers=bearer(token))).status_code == 200
        fake_clock.advance(timedelta(days=29, hours=23))
        assert (await client.get("/api/v1/records", headers=bearer(token))).status_code == 200
        fake_clock.advance(timedelta(days=30))
        expired = await client.get("/api/v1/records", headers=bearer(token))
        assert expired.status_code == 401
        await web_login(client)
        assert (await client.get(DEVICES)).json()["data"]["items"] == []


async def test_idle_alerts_follow_the_photo_sync_switch(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    alerts = FakeAlerts()
    builders = [identity_with_alerts(fake_clock, alerts), records_test_builder()]
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        handler = app.state.runtime.job_handlers().get(ALERT_IDLE_DEVICES_JOB)
        assert handler is not None

        async def run_check() -> None:
            await handler.run(JobContext(0, ALERT_IDLE_DEVICES_JOB, {}, 1, 3))

        token = (await issue_app(client))["token"]
        for _ in range(4):  # 每天打开 App，但没开自动同步
            fake_clock.advance(timedelta(days=1))
            await client.get("/api/v1/records", headers=bearer(token))
        await run_check()
        assert alerts.sent == []

        await client.patch(
            f"{DEVICES}/current", json={"photoSyncEnabled": True}, headers=bearer(token)
        )
        for _ in range(3):  # 开着同步，App 也在用，但一直没同步
            fake_clock.advance(timedelta(days=1))
            await client.get("/api/v1/records", headers=bearer(token))
        await run_check()
        assert len(alerts.sent) == 1

        await client.post(LOOKUP, json={"keys": []}, headers=bearer(token))
        fake_clock.advance(timedelta(days=2))
        await run_check()
        assert len(alerts.sent) == 1  # 同步恢复了
        await client.patch(
            f"{DEVICES}/current", json={"photoSyncEnabled": False}, headers=bearer(token)
        )
        fake_clock.advance(timedelta(days=5))
        await run_check()
        assert len(alerts.sent) == 1  # 关掉了自动同步
