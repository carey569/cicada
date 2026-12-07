"""SendNotification / SendTestNotification / 运维通知：重试、失效订阅清理、健康状态、事件、载荷。"""

import json
from datetime import UTC, datetime

import pytest

from cicada.notifications.adapters.cli import OpsNotifyCommand, RotateVapidCommand
from cicada.notifications.app.dispatch import PushDispatcher
from cicada.notifications.app.rotate_vapid_keys import RotateVapidKeys
from cicada.notifications.app.send_notification import SendNotification, SendNotificationCommand
from cicada.notifications.app.send_ops_notification import SendOpsNotification
from cicada.notifications.app.send_test_notification import (
    SendTestNotification,
    SendTestNotificationCommand,
)
from cicada.notifications.domain.errors import PushNotConfiguredError, PushSubscriptionNotFoundError
from cicada.notifications.domain.model import PushSubscription
from cicada.platform.modules import OpsNotifier
from tests.fakes import FakeClock
from tests.notifications.fakes import (
    TEST_VAPID,
    FakePushSender,
    FakeSleep,
    FakeVapidStore,
    MemoryNotificationsUow,
    browser_keys,
    http_error,
    ok_result,
)

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


class Harness:
    def __init__(self, *, configured: bool = True) -> None:
        self.uow = MemoryNotificationsUow()
        self.sender = FakePushSender()
        self.sleep = FakeSleep()
        self.clock = FakeClock(NOW)
        self.vapid = FakeVapidStore(configured=configured)
        self.dispatcher = PushDispatcher(
            lambda: self.uow, self.sender, self.clock, sleep=self.sleep
        )
        self.send = SendNotification(self.dispatcher, self.vapid)
        self.send_test = SendTestNotification(self.dispatcher, self.vapid)

    async def subscribe(self, endpoint: str, label: str | None = None) -> int:
        p256dh, auth = browser_keys()
        sub = await self.uow.subscriptions.add(
            PushSubscription.new(
                endpoint=endpoint,
                p256dh=p256dh,
                auth=auth,
                expiration_time=None,
                user_agent=None,
                device_label=label,
                now=NOW,
            )
        )
        assert sub.id is not None
        return sub.id

    def events(self, type_: str) -> list[dict[str, object]]:
        return [dict(e.data) for e in self.uow.events.events if e.type == type_]


def reminder_command(**overrides: object) -> SendNotificationCommand:
    values: dict[str, object] = {
        "title": "提醒：喝水",
        "body": "09:00",
        "url": "/reminders/1",
        "tag": "reminder-1",
        "data": {"kind": "reminder", "reminderId": "1", "fireId": "7"},
        "actions": (("complete", "完成"), ("snooze-10m", "10 分钟后")),
        "ttl_seconds": 86400,
        "urgency": "high",
    }
    values.update(overrides)
    return SendNotificationCommand(**values)  # type: ignore[arg-type]


@pytest.fixture
def harness() -> Harness:
    return Harness()


async def test_success_records_ok_and_sent_event(harness: Harness) -> None:
    sub_id = await harness.subscribe("https://push.example.com/a")
    report = await harness.send(reminder_command())
    assert (report.delivered, report.failed, report.removed) == (1, 0, 0)
    sent = harness.sender.sent[0]
    assert (sent.ttl, sent.urgency, sent.topic, sent.vapid) == (
        86400,
        "high",
        "reminder-1",
        TEST_VAPID,
    )
    payload = json.loads(sent.payload)
    assert payload["data"] == {"kind": "reminder", "reminderId": "1", "fireId": "7"}
    assert payload["actions"][1] == {"action": "snooze-10m", "title": "10 分钟后"}
    stored = await harness.uow.subscriptions.get(sub_id)
    assert stored.last_ok_at == NOW
    assert harness.events("notifications.push.sent") == [
        {"kind": "reminder", "tag": "reminder-1", "delivered": 1, "failed": 0, "removed": 0}
    ]


@pytest.mark.parametrize("status", [404, 410])
async def test_gone_subscription_is_removed(harness: Harness, status: int) -> None:
    gone = await harness.subscribe("https://push.example.com/gone", "旧手机")
    await harness.subscribe("https://push.example.com/ok")
    harness.sender.script("https://push.example.com/gone", http_error(status))
    report = await harness.send(reminder_command())
    assert (report.delivered, report.failed, report.removed) == (1, 0, 1)
    assert await harness.uow.subscriptions.find(gone) is None
    assert harness.events("notifications.subscription.removed") == [
        {"subscriptionId": str(gone), "deviceLabel": "旧手机", "reason": "gone"}
    ]
    assert harness.sleep.delays == []  # 404 / 410 不重试


async def test_429_waits_retry_after_then_succeeds(harness: Harness) -> None:
    await harness.subscribe("https://push.example.com/a")
    harness.sender.script("https://push.example.com/a", http_error(429, retry_after=2), ok_result())
    report = await harness.send(reminder_command())
    assert report.delivered == 1
    assert harness.sleep.delays == [2.0]
    assert len(harness.sender.sent) == 2


async def test_retry_after_is_capped(harness: Harness) -> None:
    await harness.subscribe("https://push.example.com/a")
    harness.sender.script(
        "https://push.example.com/a", http_error(503, retry_after=60), ok_result()
    )
    await harness.send(reminder_command())
    assert harness.sleep.delays == [5.0]


async def test_server_errors_retry_twice_then_record_failure(harness: Harness) -> None:
    sub_id = await harness.subscribe("https://push.example.com/a")
    harness.sender.script("https://push.example.com/a", http_error(500))
    report = await harness.send(reminder_command())
    assert (report.delivered, report.failed, report.removed) == (0, 1, 0)
    assert harness.sleep.delays == [1.0, 3.0]
    assert len(harness.sender.sent) == 3
    stored = await harness.uow.subscriptions.get(sub_id)
    assert stored.failure_count == 1
    assert stored.last_error == "500 error"
    assert harness.events("notifications.push.failed")[0]["failed"] == 1


async def test_client_errors_are_not_retried(harness: Harness) -> None:
    await harness.subscribe("https://push.example.com/a")
    harness.sender.script("https://push.example.com/a", http_error(403))
    report = await harness.send(reminder_command())
    assert report.failed == 1
    assert harness.sleep.delays == []


async def test_five_failed_sends_mark_unhealthy(harness: Harness) -> None:
    sub_id = await harness.subscribe("https://push.example.com/a")
    harness.sender.script("https://push.example.com/a", http_error(400))
    for _ in range(5):
        await harness.send(reminder_command())
    assert (await harness.uow.subscriptions.get(sub_id)).unhealthy


async def test_no_subscription_returns_zero_without_error(harness: Harness) -> None:
    report = await harness.send(reminder_command())
    assert (report.delivered, report.failed, report.removed) == (0, 0, 0)
    assert harness.events("notifications.push.failed") == [
        {
            "kind": "reminder",
            "tag": "reminder-1",
            "delivered": 0,
            "failed": 0,
            "removed": 0,
            "reason": "no_subscription",
        }
    ]


async def test_targets_only_given_subscriptions(harness: Harness) -> None:
    await harness.subscribe("https://push.example.com/a")
    b = await harness.subscribe("https://push.example.com/b")
    await harness.send(reminder_command(subscription_ids=(b,)))
    assert [s.endpoint for s in harness.sender.sent] == ["https://push.example.com/b"]


async def test_sends_concurrently_with_limit(harness: Harness) -> None:
    harness.sender.delay = 0.01
    for i in range(8):
        await harness.subscribe(f"https://push.example.com/{i}")
    report = await harness.send(reminder_command())
    assert report.delivered == 8
    assert 1 < harness.sender.max_in_flight <= 5


async def test_not_configured_raises() -> None:
    harness = Harness(configured=False)
    with pytest.raises(PushNotConfiguredError):
        await harness.send(reminder_command())


async def test_test_notification_names_each_device(harness: Harness) -> None:
    await harness.subscribe("https://push.example.com/a", "iPhone")
    await harness.subscribe("https://push.example.com/b")
    report = await harness.send_test(SendTestNotificationCommand())
    assert report.delivered == 2
    bodies = sorted(json.loads(s.payload)["body"] for s in harness.sender.sent)
    assert bodies == ["收到这条说明推送正常 · iPhone", "收到这条说明推送正常 · 未命名设备"]
    payload = json.loads(harness.sender.sent[0].payload)
    assert payload["data"] == {"kind": "test"}
    assert payload["actions"] == []
    assert harness.sender.sent[0].ttl == 60
    assert [r.ok for r in report.results] == [True, True]


async def test_test_notification_for_one_device(harness: Harness) -> None:
    await harness.subscribe("https://push.example.com/a")
    b = await harness.subscribe("https://push.example.com/b")
    harness.sender.script("https://push.example.com/b", http_error(400))
    report = await harness.send_test(SendTestNotificationCommand(subscription_id=b))
    assert [(r.subscription_id, r.ok) for r in report.results] == [(b, False)]
    with pytest.raises(PushSubscriptionNotFoundError):
        await harness.send_test(SendTestNotificationCommand(subscription_id=999))


async def test_ops_notify_command(harness: Harness) -> None:
    command = OpsNotifyCommand(SendOpsNotification(harness.send))
    assert isinstance(command, OpsNotifier)
    empty = await command(title="磁盘快满了", body="")
    assert not empty.ok
    await harness.subscribe("https://push.example.com/a")
    report = await command(title="磁盘快满了", body="剩余 5%")
    assert report.ok
    assert "已送达 1 台设备" in report.lines[0]
    payload = json.loads(harness.sender.sent[0].payload)
    assert payload["data"] == {"kind": "ops"}
    assert harness.sender.sent[0].urgency == "high"


async def test_ops_notify_reports_configuration_problem() -> None:
    harness = Harness(configured=False)
    report = await OpsNotifyCommand(SendOpsNotification(harness.send))(title="x", body="y")
    assert not report.ok
    assert "CICADA_VAPID_SUBJECT" in report.lines[0]


async def test_rotate_vapid_clears_subscriptions(harness: Harness) -> None:
    await harness.subscribe("https://push.example.com/a")
    report = await RotateVapidCommand(RotateVapidKeys(lambda: harness.uow, harness.vapid))()
    assert report.ok
    assert harness.vapid.regenerated == 1
    assert await harness.uow.subscriptions.count() == 0
