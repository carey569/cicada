"""pywebpush 适配器：参数、异常转换（monkeypatch pywebpush，不真的发请求）。"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pywebpush  # type: ignore[import-untyped]
import requests
from py_vapid import Vapid02  # type: ignore[import-untyped]

from cicada.notifications.adapters import webpush as adapter
from cicada.notifications.adapters.vapid import generate_vapid_keypair
from cicada.notifications.adapters.webpush import PyWebPushSender, parse_retry_after
from cicada.notifications.domain.model import PushSubscription, VapidKeys
from tests.notifications.fakes import browser_keys

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


def make_vapid() -> VapidKeys:
    public, private = generate_vapid_keypair()
    return VapidKeys(public_key=public, private_key=private, subject="mailto:me@example.com")


def make_subscription(endpoint: str = "https://push.example.com/abc") -> PushSubscription:
    p256dh, auth = browser_keys()
    return PushSubscription.new(
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        expiration_time=None,
        user_agent=None,
        device_label=None,
        now=NOW,
    )


def make_response(
    status: int, *, headers: Mapping[str, str] | None = None, text: str = ""
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.reason = {201: "Created", 404: "Not Found", 410: "Gone", 429: "Too Many"}.get(
        status, "Error"
    )
    response._content = text.encode()
    response.headers.update(headers or {})
    return response


async def test_passes_protocol_headers_and_vapid(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_webpush(**kwargs: Any) -> requests.Response:
        calls.append(kwargs)
        return make_response(201)

    monkeypatch.setattr(adapter, "webpush", fake_webpush)
    vapid = make_vapid()
    sub = make_subscription()
    result = await PyWebPushSender(timeout_seconds=7).send(
        sub, b'{"title":"x"}', vapid=vapid, ttl=86400, urgency="high", topic="reminder-1"
    )
    assert result.ok
    assert result.status_code == 201
    kwargs = calls[0]
    assert kwargs["subscription_info"] == {
        "endpoint": sub.endpoint,
        "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
    }
    assert kwargs["data"] == b'{"title":"x"}'
    assert kwargs["ttl"] == 86400
    assert kwargs["timeout"] == 7
    assert kwargs["headers"] == {"Urgency": "high", "Topic": "reminder-1"}
    assert kwargs["vapid_claims"] == {"sub": "mailto:me@example.com"}
    assert isinstance(kwargs["vapid_private_key"], Vapid02)


@pytest.mark.parametrize(("status", "gone"), [(404, True), (410, True), (400, False), (413, False)])
async def test_http_errors_are_converted(
    monkeypatch: pytest.MonkeyPatch, status: int, gone: bool
) -> None:
    def fake_webpush(**kwargs: Any) -> None:
        raise pywebpush.WebPushException("Push failed", response=make_response(status, text="nope"))

    monkeypatch.setattr(adapter, "webpush", fake_webpush)
    result = await PyWebPushSender().send(
        make_subscription(), b"{}", vapid=make_vapid(), ttl=60, urgency="normal", topic=None
    )
    assert not result.ok
    assert result.status_code == status
    assert result.gone is gone
    assert result.error is not None
    assert str(status) in result.error


async def test_429_retry_after_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_webpush(**kwargs: Any) -> None:
        raise pywebpush.WebPushException(
            "Push failed", response=make_response(429, headers={"Retry-After": "2"})
        )

    monkeypatch.setattr(adapter, "webpush", fake_webpush)
    result = await PyWebPushSender().send(
        make_subscription(), b"{}", vapid=make_vapid(), ttl=60, urgency="normal", topic=None
    )
    assert (result.status_code, result.retry_after, result.gone) == (429, 2.0, False)


async def test_network_errors_have_no_status(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_webpush(**kwargs: Any) -> None:
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr(adapter, "webpush", fake_webpush)
    result = await PyWebPushSender().send(
        make_subscription(), b"{}", vapid=make_vapid(), ttl=60, urgency="normal", topic=None
    )
    assert not result.ok
    assert result.status_code is None
    assert not result.gone


async def test_real_encryption_and_signing(monkeypatch: pytest.MonkeyPatch) -> None:
    """走真实的 pywebpush 加密和 VAPID 签名，只替换最后的 HTTP POST。"""
    posts: list[dict[str, Any]] = []
    status = {"value": 201}

    def fake_post(url: str, **kwargs: Any) -> requests.Response:
        posts.append({"url": url, **kwargs})
        return make_response(status["value"])

    monkeypatch.setattr(pywebpush.requests, "post", fake_post)
    vapid = make_vapid()
    sender = PyWebPushSender()
    sub = make_subscription("https://push.example.com/real")
    result = await sender.send(
        sub, '{"title":"提醒"}'.encode(), vapid=vapid, ttl=3600, urgency="high", topic="t1"
    )
    assert result.ok
    headers = posts[0]["headers"]
    assert posts[0]["url"] == sub.endpoint
    assert headers["ttl"] == "3600"
    assert headers["Urgency"] == "high"
    assert headers["Topic"] == "t1"
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["Authorization"].startswith("vapid t=")
    assert f"k={vapid.public_key}" in headers["Authorization"]
    assert posts[0]["data"] != '{"title":"提醒"}'.encode()  # 已加密

    status["value"] = 410
    gone = await sender.send(sub, b"{}", vapid=vapid, ttl=60, urgency="normal", topic=None)
    assert gone.gone
    assert gone.status_code == 410


def test_parse_retry_after() -> None:
    assert parse_retry_after("3") == 3.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("soon") is None
    when = NOW + timedelta(seconds=30)
    assert parse_retry_after(when.strftime("%a, %d %b %Y %H:%M:%S GMT"), now=NOW) == 30.0
