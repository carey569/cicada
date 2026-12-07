"""HTTP 层：登录、退出、/auth/me、Cookie 属性、限流、会话过期 / 纪元 / 续期、CSRF、安全头。"""

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import text
from starlette.types import Message

from cicada.identity.adapters.api.cookies import SessionCookie
from cicada.identity.adapters.api.csrf import CsrfPolicy
from cicada.identity.adapters.api.middleware import SessionMiddleware
from cicada.identity.adapters.crypto.jwt_issuer import JwtTokenIssuer
from cicada.identity.adapters.db.credential_store import JWT_SECRET_KEY
from cicada.identity.app.verify_session import VerifySession
from cicada.identity.module import IdentitySettings
from cicada.main import create_app
from cicada.platform.api import ApiModel, encode_sse, sse_response
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.modules import BuildContext, DomainModule
from cicada.platform.security.downloads import file_download_response
from cicada.platform.settings_store import SettingsStore
from tests.conftest import TEST_PUBLIC_ORIGIN
from tests.fakes import FakeClock
from tests.identity.support import (
    CSRF_HEADERS,
    GOOD_PASSWORD,
    InMemoryCredentialStore,
    Sleeps,
    app_client,
    cookie_value,
    identity_builder,
    identity_config,
    set_password,
)

LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"
DEV_COOKIE = "cicada_session"
SECURE_COOKIE = "__Host-cicada_session"


class Chunk(ApiModel):
    delta: str


def build_probe(ctx: BuildContext) -> DomainModule:
    """测试用模块：SSE 和文件下载各一个受保护的接口。"""
    router = APIRouter(prefix="/probe")

    @router.get("/stream")
    async def stream() -> StreamingResponse:
        async def events() -> AsyncIterator[bytes]:
            yield encode_sse("text", Chunk(delta="你好"))

        return sse_response(events())

    @router.get("/file")
    async def download() -> FileResponse:
        path = Path(ctx.settings.data_dir) / "report.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%PDF-1.4\n%%EOF\n")
        return file_download_response(path, mime="application/pdf", filename="报告.pdf")

    return DomainModule(name="probe", routers=[router])


async def login(
    client: httpx.AsyncClient, password: str = GOOD_PASSWORD, **headers: str
) -> httpx.Response:
    return await client.post(
        LOGIN, json={"password": password}, headers={**CSRF_HEADERS, **headers}
    )


def with_cookie(token: str, name: str = DEV_COOKIE) -> dict[str, str]:
    return {"Cookie": f"{name}={token}"}


@pytest.fixture
def builders(fake_clock: FakeClock) -> list:  # type: ignore[type-arg]
    return [identity_builder(fake_clock), build_probe]


async def test_login_sets_cookie_and_me_works(
    settings: Settings,
    database: Database,
    fake_clock: FakeClock,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        response = await login(client)
        assert response.status_code == 200
        body = response.json()
        assert body["code"] == "OK"
        assert body["data"]["expiresAt"].startswith("2027-01-06T02:00:00")
        assert response.headers["cache-control"] == "no-store"
        set_cookie = response.headers["set-cookie"]
        assert set_cookie.startswith(f"{DEV_COOKIE}=")
        assert "Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax" in set_cookie
        assert "Secure" not in set_cookie
        me = await client.get(ME)
        assert me.status_code == 200
        assert me.json()["data"] == {
            "authenticated": True,
            "expiresAt": body["data"]["expiresAt"],
            "timezone": "Asia/Shanghai",
        }
        assert me.headers["cache-control"] == "no-store"
    async with database.transaction() as session:
        types = (await session.execute(text("SELECT type FROM events ORDER BY id"))).scalars()
        assert list(types) == ["identity.password.changed", "identity.login.succeeded"]


async def test_secure_cookie_attributes(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    builder = identity_builder(fake_clock, config=identity_config(cookie_secure=True))
    async with app_client(settings, [builder]) as (app, client):
        await set_password(app)
        response = await login(client)
        set_cookie = response.headers["set-cookie"]
        assert set_cookie.startswith(f"{SECURE_COOKIE}=")
        for part in ("Max-Age=2592000", "Path=/", "HttpOnly", "Secure", "SameSite=Lax"):
            assert f"; {part}" in set_cookie
        assert "Domain" not in set_cookie
        token = cookie_value(response, SECURE_COOKIE)
        assert token
        client.cookies.clear()
        assert (await client.get(ME, headers=with_cookie(token, SECURE_COOKIE))).status_code == 200
        # 名字不对的 Cookie 不认
        assert (await client.get(ME, headers=with_cookie(token, DEV_COOKIE))).status_code == 401


async def test_login_failures(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        not_set = await login(client)
        assert not_set.status_code == 409
        assert not_set.json()["code"] == "PASSWORD_NOT_SET"
        await set_password(app)
        wrong = await login(client, "wrong password!!")
        assert wrong.status_code == 401
        body = wrong.json()
        assert body["code"] == "LOGIN_FAILED"
        assert body["message"] == "密码不正确"
        assert body["requestId"] == wrong.headers["x-request-id"]
        assert "set-cookie" not in wrong.headers
        too_long = await login(client, "x" * 257)
        assert too_long.status_code == 400
        assert too_long.json()["code"] == "INVALID_ARGUMENT"
        empty = await client.post(LOGIN, json={}, headers=CSRF_HEADERS)
        assert empty.status_code == 400


async def test_login_throttled(
    settings: Settings,
    database: Database,
    fake_clock: FakeClock,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        for _ in range(5):
            assert (await login(client, "wrong password!!")).status_code == 401
        throttled = await login(client)
        assert throttled.status_code == 429
        assert throttled.headers["retry-after"] == "60"
        body = throttled.json()
        assert body["code"] == "LOGIN_THROTTLED"
        assert body["data"] == {"retryAfterSeconds": 60}
        fake_clock.advance(timedelta(seconds=61))
        assert (await login(client)).status_code == 200


async def test_global_failures_slow_down_login(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    sleeps = Sleeps()
    async with app_client(settings, [identity_builder(fake_clock, sleeps=sleeps)]) as (app, client):
        await set_password(app)
        async with database.transaction() as session:
            await session.execute(
                text(
                    "INSERT INTO login_attempts (client_ip, succeeded, created_at) "
                    "SELECT '198.51.100.9'::inet, false, :at FROM generate_series(1, 100)"
                ),
                {"at": fake_clock.now()},
            )
        assert (await login(client)).status_code == 200
        assert sleeps.calls == [3.0]


async def test_unauthenticated_requests(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (_app, client):
        response = await client.get(ME)
        assert response.status_code == 401
        body = response.json()
        assert body == {
            "code": "UNAUTHENTICATED",
            "message": "未登录或登录已失效",
            "data": None,
            "requestId": response.headers["x-request-id"],
        }
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
        garbage = await client.get(ME, headers=with_cookie("not-a-jwt"))
        assert garbage.status_code == 401
        assert garbage.headers["set-cookie"].startswith(f"{DEV_COOKIE}=; Max-Age=0;")
        # 不在 /api 下的路径同样要登录（默认拒绝）
        assert (await client.get("/anything")).status_code == 401


async def test_session_expiry(
    settings: Settings,
    database: Database,
    fake_clock: FakeClock,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        await login(client)
        fake_clock.advance(timedelta(days=30))
        response = await client.get(ME)
        assert response.status_code == 401
        assert "Max-Age=0" in response.headers["set-cookie"]


async def test_password_change_revokes_sessions(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        await login(client)
        assert (await client.get(ME)).status_code == 200
        await set_password(app, "a brand new password")
        assert (await client.get(ME)).status_code == 401
        assert (await login(client, "a brand new password")).status_code == 200
        assert (await client.get(ME)).status_code == 200


async def test_session_renewal(
    settings: Settings,
    database: Database,
    fake_clock: FakeClock,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        first = cookie_value(await login(client), DEV_COOKIE)
        fake_clock.advance(timedelta(days=6))
        assert "set-cookie" not in (await client.get(ME)).headers
        fake_clock.advance(timedelta(days=2))
        response = await client.get(ME)
        assert response.status_code == 200
        renewed = cookie_value(response, DEV_COOKIE)
        assert renewed
        assert renewed != first
        assert "Max-Age=2592000" in response.headers["set-cookie"]
        assert response.json()["data"]["expiresAt"].startswith("2027-01-14T02:00:00")
        fake_clock.advance(timedelta(days=25))  # 第一次签发后 33 天，续期过的令牌仍有效
        assert (await client.get(ME)).status_code == 200


async def test_sse_response_carries_renewal_cookie(
    settings: Settings,
    database: Database,
    fake_clock: FakeClock,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        await login(client)
        fake_clock.advance(timedelta(days=8))
        response = await client.get("/api/v1/probe/stream")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert cookie_value(response, DEV_COOKIE)
        assert response.headers["cache-control"] == "no-store"
        assert "event: text" in response.text


async def test_download_keeps_its_own_headers(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        await login(client)
        response = await client.get("/api/v1/probe/file")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert response.headers["cross-origin-resource-policy"] == "same-origin"
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.content.startswith(b"%PDF-")


async def test_logout(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        token = cookie_value(await login(client), DEV_COOKIE)
        assert token
        response = await client.post(LOGOUT, headers=CSRF_HEADERS)
        assert response.status_code == 200
        assert response.json()["data"] is None
        assert response.headers["set-cookie"] == (
            f"{DEV_COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"
        )
        assert (await client.get(ME)).status_code == 401
        # 只退出当前设备：令牌本身在过期前仍有效（浏览器已经没有了）
        assert (await client.get(ME, headers=with_cookie(token))).status_code == 200
        all_devices = await client.post(
            LOGOUT, json={"allDevices": True}, headers={**CSRF_HEADERS, **with_cookie(token)}
        )
        assert all_devices.status_code == 200
        assert (await client.get(ME, headers=with_cookie(token))).status_code == 401
        assert (await client.post(LOGOUT, headers=CSRF_HEADERS)).status_code == 401


async def test_logout_is_not_undone_by_renewal(
    settings: Settings,
    database: Database,
    fake_clock: FakeClock,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        await login(client)
        fake_clock.advance(timedelta(days=8))  # 这次请求需要续期
        response = await client.post(LOGOUT, headers=CSRF_HEADERS)
        cookies = response.headers.get_list("set-cookie")
        assert cookies == [f"{DEV_COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"]


@pytest.mark.parametrize(
    "headers",
    [
        {},  # 缺 X-Cicada-Csrf
        {"X-Cicada-Csrf": "0"},
        {**CSRF_HEADERS, "Origin": "https://evil.example"},
        {**CSRF_HEADERS, "Origin": "null"},
        {**CSRF_HEADERS, "Origin": "http://localhost:5174"},
        {**CSRF_HEADERS, "Sec-Fetch-Site": "cross-site"},
        {**CSRF_HEADERS, "Sec-Fetch-Site": "same-site"},
    ],
)
async def test_csrf_rejects_login(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
    headers: dict[str, str],
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        response = await client.post(LOGIN, json={"password": GOOD_PASSWORD}, headers=headers)
        assert response.status_code == 403
        body = response.json()
        assert body["code"] == "CSRF_CHECK_FAILED"
        assert body["requestId"]
        assert "set-cookie" not in response.headers


async def test_csrf_accepts_same_origin_and_protects_logout(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, client):
        await set_password(app)
        ok = await login(
            client, Origin="http://LOCALHOST:5173", **{"Sec-Fetch-Site": "same-origin"}
        )
        assert ok.status_code == 200
        assert (await login(client, **{"Sec-Fetch-Site": "none"})).status_code == 200
        # 已登录也要过 CSRF 检查；GET 不需要
        forged = await client.post(LOGOUT, headers={"Origin": "https://evil.example"})
        assert forged.status_code == 403
        assert (await client.get(ME)).status_code == 200


async def test_health_checks_are_public(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (_app, client):
        assert (await client.get("/api/v1/health/live")).status_code == 200
        # 免会话名单精确到方法：HEAD 不在名单里
        assert (await client.head("/api/v1/health/live")).status_code == 401
        ready = await client.get("/api/v1/health/ready")
        assert ready.status_code in (200, 503)
        assert ready.json()["code"] in ("OK", "UNAVAILABLE")
        assert (await client.get("/api/v1/system/status")).status_code == 401


async def test_jwt_secret_generated_on_startup(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    builder = identity_builder(fake_clock, config=identity_config(jwt_secret=None))
    async with app_client(settings, [builder]) as (app, client):
        await set_password(app)
        assert (await login(client)).status_code == 200
        assert (await client.get(ME)).status_code == 200
    secret = await SettingsStore(database.session_factory).get(JWT_SECRET_KEY)
    assert isinstance(secret, str)
    assert len(secret) >= 43


async def test_error_codes_registered(
    settings: Settings,
    database: Database,
    builders: list,  # type: ignore[type-arg]
) -> None:
    async with app_client(settings, builders) as (app, _client):
        codes = {info.code: info.status for info in app.state.runtime.errors.codes()}
    assert codes["LOGIN_FAILED"] == 401
    assert codes["LOGIN_THROTTLED"] == 429
    assert codes["PASSWORD_NOT_SET"] == 409
    assert codes["CSRF_CHECK_FAILED"] == 403
    assert codes["UNAUTHENTICATED"] == 401


def test_cookie_secure_false_rejected_for_https(settings: Settings) -> None:
    prod = settings.model_copy(update={"public_origin": "https://brain.example.com"})
    builder = identity_builder(config=identity_config(cookie_secure=False))
    with pytest.raises(ValueError, match="CICADA_COOKIE_SECURE"):
        create_app(prod, builders=[builder])
    # https + Secure Cookie 正常
    create_app(prod, builders=[identity_builder(config=identity_config(cookie_secure=True))])


def test_identity_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CICADA_JWT_SECRET", "")
    monkeypatch.setenv("CICADA_COOKIE_SECURE", "false")
    config = IdentitySettings(_env_file=None)  # type: ignore[call-arg]
    assert config.jwt_secret is None
    assert config.cookie_secure is False
    monkeypatch.setenv("CICADA_JWT_SECRET", "short")
    with pytest.raises(ValidationError, match="32"):
        IdentitySettings(_env_file=None)  # type: ignore[call-arg]
    monkeypatch.delenv("CICADA_JWT_SECRET")
    monkeypatch.delenv("CICADA_COOKIE_SECURE")
    assert IdentitySettings(_env_file=None).cookie_secure is True  # type: ignore[call-arg]


async def test_websocket_connections_rejected(fake_clock: FakeClock) -> None:
    store = InMemoryCredentialStore()
    middleware = SessionMiddleware(
        FastAPI(),
        verify=VerifySession(JwtTokenIssuer(fake_clock), store, fake_clock),
        cookie=SessionCookie(secure=False),
        csrf=CsrfPolicy(TEST_PUBLIC_ORIGIN),
    )
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        sent.append(message)

    await middleware({"type": "websocket", "path": "/api/v1/ws", "headers": []}, receive, send)
    assert sent == [{"type": "websocket.close", "code": 1008}]
