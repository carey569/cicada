"""订阅仓储（真实数据库）。"""

from datetime import UTC, datetime, timedelta

from cicada.notifications.adapters.db.uow import NotificationsUnitOfWork
from cicada.notifications.domain.model import PushSubscription
from cicada.platform.db import Database
from tests.notifications.fakes import browser_keys

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


def new_subscription(endpoint: str) -> PushSubscription:
    p256dh, auth = browser_keys()
    return PushSubscription.new(
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        expiration_time=NOW + timedelta(days=30),
        user_agent="UA",
        device_label="Mac",
        now=NOW,
    )


async def test_round_trip_and_eviction_order(database: Database) -> None:
    async with NotificationsUnitOfWork(database.session_factory) as uow:
        a = await uow.subscriptions.add(new_subscription("https://push.example.com/a"))
        b = await uow.subscriptions.add(new_subscription("https://push.example.com/b"))
        c = await uow.subscriptions.add(new_subscription("https://push.example.com/c"))
        assert a.id is not None
        assert b.id is not None
        assert c.id is not None
        assert a.created_at == NOW
        b.record_success(NOW + timedelta(hours=1))
        await uow.subscriptions.save(b)
        a.record_success(NOW + timedelta(hours=2))
        await uow.subscriptions.save(a)
        await uow.commit()

    async with NotificationsUnitOfWork(database.session_factory) as uow:
        assert await uow.subscriptions.count() == 3
        found = await uow.subscriptions.get_by_endpoint(
            "https://push.example.com/b", for_update=True
        )
        assert found is not None
        assert found.last_ok_at == NOW + timedelta(hours=1)
        assert found.expiration_time == NOW + timedelta(days=30)
        victim = await uow.subscriptions.oldest_for_eviction(exclude=c.id)
        assert victim is not None
        assert victim.id == b.id
        victim = await uow.subscriptions.oldest_for_eviction(exclude=a.id)
        assert victim is not None
        assert victim.id == c.id
        assert [s.id for s in await uow.subscriptions.list_by_ids([c.id, a.id, 999])] == [
            a.id,
            c.id,
        ]
        assert await uow.subscriptions.delete(a.id)
        assert not await uow.subscriptions.delete(a.id)
        assert await uow.subscriptions.delete_all() == 2
        await uow.commit()
