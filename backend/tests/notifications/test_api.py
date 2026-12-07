"""推送订阅接口：统一响应体、状态码、错误码（真实数据库 + 假的推送发送和 DNS 解析）。"""

import base64
from typing import Any

import httpx
import pytest

from cicada.notifications.adapters.api.schemas import SubscribeIn, SubscriptionKeysIn
from cicada.notifications.module import NotificationsSettings, make_builder
from cicada.platform.modules import ModuleBuilder
from tests.conftest import ClientFactory
from tests.notifications.fakes import (
    FakePushSender,
    FakeSleep,
    browser_keys,
    http_error,
    public_resolver,
)


def builder(
    sender: FakePushSender, *, subject: str | None = "mailto:me@example.com"
) -> ModuleBuilder:
    return make_builder(
        settings=NotificationsSettings(_env_file=None, vapid_subject=subject),  # type: ignore[call-arg]
        sender=sender,
        resolver=public_resolver(),
        sleep=FakeSleep(),
    )


def subscription_body(endpoint: str, **extra: Any) -> dict[str, Any]:
    p256dh, auth = browser_keys()
    return {
        "endpoint": endpoint,
        "expirationTime": None,
        "keys": {"p256dh": p256dh, "auth": auth},
        **extra,
    }


def assert_envelope(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert set(body) == {"code", "message", "data", "requestId"}
    assert body["code"] == code
    assert body["requestId"]
    return body


@pytest.fixture
def sender() -> FakePushSender:
    return FakePushSender()


async def test_vapid_public_key(client_factory: ClientFactory, sender: FakePushSender) -> None:
    async with client_factory([builder(sender)]) as client:
        body = assert_envelope(
            await client.get("/api/v1/push-subscriptions/vapid-public-key"), 200, "OK"
        )
        key = body["data"]["publicKey"]
        raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
        assert len(raw) == 65
        again = await client.get("/api/v1/push-subscriptions/vapid-public-key")
        assert again.json()["data"]["publicKey"] == key


async def test_push_not_configured(client_factory: ClientFactory, sender: FakePushSender) -> None:
    # 测试配置的 CICADA_PUBLIC_ORIGIN 是 http://localhost，不能作为 VAPID subject
    async with client_factory([builder(sender, subject=None)]) as client:
        body = assert_envelope(
            await client.get("/api/v1/push-subscriptions/vapid-public-key"),
            503,
            "PUSH_NOT_CONFIGURED",
        )
        assert "CICADA_VAPID_SUBJECT" in body["message"]
        response = await client.post("/api/v1/push-subscriptions/test", json={})
        assert_envelope(response, 503, "PUSH_NOT_CONFIGURED")


async def test_subscribe_list_test_and_delete(
    client_factory: ClientFactory, sender: FakePushSender
) -> None:
    async with client_factory([builder(sender)]) as client:
        first = subscription_body(
            "https://fcm.googleapis.com/fcm/send/abc",
            deviceLabel="Android",
            expirationTime=1893456000000,
        )
        created = assert_envelope(
            await client.post("/api/v1/push-subscriptions", json=first), 201, "OK"
        )
        sub_id = created["data"]["id"]
        assert created["data"]["deviceLabel"] == "Android"
        assert isinstance(sub_id, str)

        again = await client.post("/api/v1/push-subscriptions", json=first)
        assert_envelope(again, 200, "OK")
        assert again.json()["data"]["id"] == sub_id

        second = subscription_body("https://web.push.apple.com/xyz")
        other = await client.post(
            "/api/v1/push-subscriptions", json=second, headers={"User-Agent": "iPhone Safari"}
        )
        other_id = assert_envelope(other, 201, "OK")["data"]["id"]

        listed = assert_envelope(await client.get("/api/v1/push-subscriptions"), 200, "OK")["data"]
        assert listed["total"] == 2
        assert listed["page"] == 1
        assert listed["pageSize"] == 20
        item = listed["items"][1]
        assert item["id"] == other_id
        assert item["userAgent"] == "iPhone Safari"
        assert set(item) >= {
            "deviceLabel",
            "createdAt",
            "lastOkAt",
            "lastErrorAt",
            "lastError",
            "unhealthy",
        }

        sender.script("https://web.push.apple.com/xyz", http_error(410))
        tested = assert_envelope(await client.post("/api/v1/push-subscriptions/test"), 200, "OK")[
            "data"
        ]
        assert (tested["delivered"], tested["failed"], tested["removed"]) == (1, 0, 1)
        assert {r["subscriptionId"]: r["ok"] for r in tested["results"]} == {
            sub_id: True,
            other_id: False,
        }

        one = await client.post("/api/v1/push-subscriptions/test", json={"subscriptionId": sub_id})
        assert [
            r["subscriptionId"] for r in assert_envelope(one, 200, "OK")["data"]["results"]
        ] == [sub_id]

        missing = await client.post(
            "/api/v1/push-subscriptions/test", json={"subscriptionId": other_id}
        )
        assert_envelope(missing, 404, "PUSH_SUBSCRIPTION_NOT_FOUND")

        deleted = assert_envelope(
            await client.delete(f"/api/v1/push-subscriptions/{sub_id}"), 200, "OK"
        )
        assert deleted["data"] is None
        assert_envelope(
            await client.delete(f"/api/v1/push-subscriptions/{sub_id}"),
            404,
            "PUSH_SUBSCRIPTION_NOT_FOUND",
        )


@pytest.mark.parametrize(
    "endpoint",
    ["http://push.example.com/a", "https://127.0.0.1/a", "https://10.0.0.5/a"],
)
async def test_unsafe_endpoint_is_invalid_argument(
    client_factory: ClientFactory, sender: FakePushSender, endpoint: str
) -> None:
    async with client_factory([builder(sender)]) as client:
        response = await client.post("/api/v1/push-subscriptions", json=subscription_body(endpoint))
        assert_envelope(response, 400, "INVALID_ARGUMENT")


async def test_bad_request_bodies(client_factory: ClientFactory, sender: FakePushSender) -> None:
    async with client_factory([builder(sender)]) as client:
        bad_keys = {
            "endpoint": "https://push.example.com/a",
            "keys": {"p256dh": "abc", "auth": "def"},
        }
        assert_envelope(
            await client.post("/api/v1/push-subscriptions", json=bad_keys), 400, "INVALID_ARGUMENT"
        )
        missing = await client.post(
            "/api/v1/push-subscriptions", json={"endpoint": "https://x.example/a"}
        )
        body = assert_envelope(missing, 400, "INVALID_ARGUMENT")
        assert body["data"]["errors"]
        assert_envelope(
            await client.delete("/api/v1/push-subscriptions/abc"), 400, "INVALID_ARGUMENT"
        )
        assert_envelope(
            await client.post("/api/v1/push-subscriptions/test", json={"subscriptionId": "x"}),
            400,
            "INVALID_ARGUMENT",
        )


def test_subscription_keys_use_browser_field_names() -> None:
    """OpenAPI 里的键名要和浏览器 PushSubscription.toJSON() 一致（p256dh，不是 p256Dh）。"""
    schema = SubscriptionKeysIn.model_json_schema(by_alias=True)
    assert set(schema["properties"]) == {"p256dh", "auth"}
    p256dh, auth = browser_keys()
    parsed = SubscribeIn.model_validate(
        {"endpoint": "https://push.example.com/x", "keys": {"p256dh": p256dh, "auth": auth}}
    )
    assert parsed.keys.p256dh == p256dh
