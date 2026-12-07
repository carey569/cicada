"""Subscribe / Unsubscribe / ListSubscriptions：按 endpoint upsert、数量上限、事件。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.notifications.adapters.endpoint_guard import PublicEndpointGuard
from cicada.notifications.app.list_subscriptions import ListSubscriptions
from cicada.notifications.app.subscribe import Subscribe, SubscribeCommand
from cicada.notifications.app.unsubscribe import Unsubscribe
from cicada.notifications.domain.errors import (
    InvalidPushEndpointError,
    PushSubscriptionNotFoundError,
)
from tests.fakes import FakeClock
from tests.notifications.fakes import (
    AllowAllGuard,
    MemoryNotificationsUow,
    browser_keys,
    public_resolver,
)

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


def command(endpoint: str, label: str | None = None) -> SubscribeCommand:
    p256dh, auth = browser_keys()
    return SubscribeCommand(endpoint=endpoint, p256dh=p256dh, auth=auth, device_label=label)


@pytest.fixture
def uow() -> MemoryNotificationsUow:
    return MemoryNotificationsUow()


async def test_subscribe_creates_then_updates(uow: MemoryNotificationsUow) -> None:
    subscribe = Subscribe(lambda: uow, AllowAllGuard(), FakeClock(NOW))
    first = await subscribe(command("https://push.example.com/a", "iPhone"))
    assert first.created
    sub = await uow.subscriptions.get(first.subscription.id)
    sub.record_failure(NOW, "boom")
    await uow.subscriptions.save(sub)

    again = await subscribe(command("https://push.example.com/a"))
    assert not again.created
    assert again.subscription.id == first.subscription.id
    stored = await uow.subscriptions.get(first.subscription.id)
    assert stored.failure_count == 0
    assert stored.device_label == "iPhone"
    created = [e for e in uow.events.events if e.type == "notifications.subscription.created"]
    assert [e.data for e in created] == [
        {"subscriptionId": str(first.subscription.id), "deviceLabel": "iPhone"}
    ]


async def test_limit_evicts_least_recently_successful(uow: MemoryNotificationsUow) -> None:
    clock = FakeClock(NOW)
    subscribe = Subscribe(lambda: uow, AllowAllGuard(), clock, max_subscriptions=2)
    a = (await subscribe(command("https://push.example.com/a"))).subscription.id
    b = (await subscribe(command("https://push.example.com/b"))).subscription.id
    for sub_id, when in ((a, NOW + timedelta(hours=2)), (b, NOW + timedelta(hours=1))):
        sub = await uow.subscriptions.get(sub_id)
        sub.record_success(when)
        await uow.subscriptions.save(sub)
    c = (await subscribe(command("https://push.example.com/c"))).subscription.id
    remaining = {s.id for s in await uow.subscriptions.list_all()}
    assert remaining == {a, c}  # b 最近一次成功最早
    removed = [e.data for e in uow.events.events if e.type == "notifications.subscription.removed"]
    assert removed == [{"subscriptionId": str(b), "deviceLabel": None, "reason": "limit"}]


async def test_guard_rejection_writes_nothing(uow: MemoryNotificationsUow) -> None:
    subscribe = Subscribe(
        lambda: uow, PublicEndpointGuard(public_resolver("10.0.0.5")), FakeClock(NOW)
    )
    with pytest.raises(InvalidPushEndpointError):
        await subscribe(command("https://push.example.com/a"))
    assert await uow.subscriptions.count() == 0


async def test_unsubscribe(uow: MemoryNotificationsUow) -> None:
    created = await Subscribe(lambda: uow, AllowAllGuard(), FakeClock(NOW))(
        command("https://push.example.com/a", "Mac")
    )
    unsubscribe = Unsubscribe(lambda: uow)
    await unsubscribe(created.subscription.id)
    assert await ListSubscriptions(lambda: uow)() == []
    removed = [e.data for e in uow.events.events if e.type == "notifications.subscription.removed"]
    assert removed == [
        {"subscriptionId": str(created.subscription.id), "deviceLabel": "Mac", "reason": "user"}
    ]
    with pytest.raises(PushSubscriptionNotFoundError):
        await unsubscribe(created.subscription.id)
