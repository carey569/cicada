"""推送订阅的健康状态、密钥校验；推送载荷的格式、截断、topic。"""

import json
from datetime import UTC, datetime, timedelta

import pytest

from cicada.notifications.domain.errors import InvalidPushMessageError, InvalidSubscriptionError
from cicada.notifications.domain.model import PushSubscription
from cicada.notifications.domain.payload import (
    MAX_PAYLOAD_BYTES,
    PushAction,
    PushMessage,
    topic_for,
)
from tests.notifications.fakes import b64url, browser_keys

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


def make_subscription() -> PushSubscription:
    p256dh, auth = browser_keys()
    return PushSubscription.new(
        endpoint="https://push.example.com/abc",
        p256dh=p256dh,
        auth=auth,
        expiration_time=None,
        user_agent="  Mozilla/5.0  ",
        device_label="iPhone",
        now=NOW,
    )


def test_new_subscription_trims_fields() -> None:
    sub = make_subscription()
    assert sub.user_agent == "Mozilla/5.0"
    assert sub.failure_count == 0
    assert sub.created_at == NOW


@pytest.mark.parametrize(
    ("p256dh", "auth"),
    [
        ("not base64!!", b64url(b"0123456789abcdef")),
        (b64url(b"\x04" + b"a" * 10), b64url(b"0123456789abcdef")),
        (b64url(b"\x05" + b"a" * 64), b64url(b"0123456789abcdef")),
        (None, b64url(b"short")),
    ],
)
def test_rejects_bad_keys(p256dh: str | None, auth: str) -> None:
    good, _ = browser_keys()
    with pytest.raises(InvalidSubscriptionError):
        PushSubscription.new(
            endpoint="https://push.example.com/abc",
            p256dh=p256dh or good,
            auth=auth,
            expiration_time=None,
            user_agent=None,
            device_label=None,
            now=NOW,
        )


def test_five_consecutive_failures_make_subscription_unhealthy() -> None:
    sub = make_subscription()
    for i in range(4):
        sub.record_failure(NOW + timedelta(minutes=i), "500 error")
    assert not sub.unhealthy
    sub.record_failure(NOW, "x" * 1000)
    assert sub.unhealthy
    assert sub.last_error is not None
    assert len(sub.last_error) == 500
    sub.record_success(NOW + timedelta(hours=1))
    assert not sub.unhealthy
    assert sub.last_ok_at == NOW + timedelta(hours=1)


def test_refresh_updates_keys_and_resets_failures() -> None:
    sub = make_subscription()
    sub.record_failure(NOW, "boom")
    p256dh, auth = browser_keys()
    sub.refresh(
        p256dh=p256dh, auth=auth, expiration_time=None, user_agent=None, device_label=None, now=NOW
    )
    assert sub.p256dh == p256dh
    assert sub.failure_count == 0
    assert sub.device_label == "iPhone"  # 没给新设备名时保留旧的
    assert sub.display_name == "iPhone"


def test_payload_matches_shared_convention() -> None:
    message = PushMessage(
        title="提醒：给妈妈打电话",
        body="19:00 · 来自记录 #123",
        url="/reminders/45",
        tag="reminder-45",
        data={"kind": "reminder", "reminderId": "45", "fireId": "901"},
        actions=(PushAction("complete", "完成"), PushAction("snooze-10m", "10 分钟后")),
    )
    assert json.loads(message.encode()) == {
        "title": "提醒：给妈妈打电话",
        "body": "19:00 · 来自记录 #123",
        "url": "/reminders/45",
        "tag": "reminder-45",
        "data": {"kind": "reminder", "reminderId": "45", "fireId": "901"},
        "actions": [
            {"action": "complete", "title": "完成"},
            {"action": "snooze-10m", "title": "10 分钟后"},
        ],
    }


def test_payload_without_actions_has_empty_list() -> None:
    message = PushMessage(
        title="测试推送", body="", url="/settings", tag="test", data={"kind": "test"}
    )
    assert json.loads(message.encode())["actions"] == []


def test_long_body_is_truncated_to_fit_3kb() -> None:
    message = PushMessage(
        title="提醒",
        body="很长" * 3000,
        url="/reminders/1",
        tag="reminder-1",
        data={"kind": "reminder"},
    )
    payload = message.encode()
    assert len(payload) <= MAX_PAYLOAD_BYTES
    body = json.loads(payload)["body"]
    assert body.endswith("…")
    assert len(body) > 100


@pytest.mark.parametrize(
    "kwargs",
    [
        {"data": {}},
        {"data": {"kind": "unknown-kind"}},
        {"url": "https://evil.example/"},
        {"url": "//evil.example/"},
        {"title": "  "},
        {"tag": ""},
    ],
)
def test_invalid_messages_are_rejected(kwargs: dict[str, object]) -> None:
    base: dict[str, object] = {
        "title": "t",
        "body": "b",
        "url": "/",
        "tag": "x",
        "data": {"kind": "ops"},
    }
    base.update(kwargs)
    with pytest.raises(InvalidPushMessageError):
        PushMessage(**base)  # type: ignore[arg-type]


def test_topic_only_for_safe_tags() -> None:
    assert topic_for("reminder-45") == "reminder-45"
    assert topic_for("测试") is None
    assert topic_for("a" * 33) is None
