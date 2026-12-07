"""装了 identity 的完整链路：没登录 401；登录后写请求要带 ``X-Cicada-Csrf: 1``；SSE 照常工作。"""

import pytest

from cicada.assistant.module import AssistantParts
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.llm.testing import fake_chat
from tests.assistant.support import BASE, FakeRecordStore, app_builders, parse_sse
from tests.fakes import FakeClock
from tests.identity.support import (
    CSRF_HEADERS,
    GOOD_PASSWORD,
    app_client,
    cookie_value,
    identity_builder,
    login_headers,
    set_password,
)

pytestmark = pytest.mark.usefixtures("database")


async def test_conversation_routes_behind_login(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    captured: list[AssistantParts] = []
    builders = [
        identity_builder(fake_clock),
        *app_builders(fake_clock, FakeRecordStore(), captured),
    ]
    async with app_client(settings, builders) as (app, client):
        # 没登录：全部 401
        response = await client.post(BASE, json={}, headers=CSRF_HEADERS)
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHENTICATED"
        assert (await client.get(BASE)).status_code == 401
        assert (
            await client.post(f"{BASE}/1/messages", json={"text": "x"}, headers=CSRF_HEADERS)
        ).status_code == 401

        await set_password(app)
        login = await client.post(
            "/api/v1/auth/login", json={"password": GOOD_PASSWORD}, headers=login_headers()
        )
        assert login.status_code == 200
        assert cookie_value(login, "cicada_session")

        # 写请求不带 CSRF 头：403
        response = await client.post(BASE, json={})
        assert response.status_code == 403
        assert response.json()["code"] == "CSRF_CHECK_FAILED"

        created = await client.post(BASE, json={}, headers=CSRF_HEADERS)
        assert created.status_code == 201
        cid = created.json()["data"]["id"]
        fake_chat(captured[-1].router).script(["你好"])
        response = await client.post(
            f"{BASE}/{cid}/messages", json={"text": "嗨"}, headers=CSRF_HEADERS
        )
        assert response.status_code == 200
        events = parse_sse(response.text)
        assert [e for e, _ in events] == ["turn", "thinking", "text", "text", "done"]
        assert "".join(d["delta"] for e, d in events if e == "text") == "你好"
        await captured[-1].supervisor.drain()
        listed = await client.get(BASE)
        assert listed.status_code == 200
        assert listed.json()["data"]["total"] == 1
