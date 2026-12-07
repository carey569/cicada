"""notifications 测试用的替身：内存版仓储和 UnitOfWork、可编排的推送发送、假的 VAPID 存储。"""

import asyncio
import base64
import copy
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from cicada.notifications.app.ports import PushResult, Urgency
from cicada.notifications.domain.errors import PushNotConfiguredError, PushSubscriptionNotFoundError
from cicada.notifications.domain.model import PushSubscription, SubscriptionId, VapidKeys
from tests.fakes import InMemoryUnitOfWork


def b64url(raw: bytes) -> str:
    """无填充的 base64url。"""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def browser_keys() -> tuple[str, str]:
    """模拟浏览器生成的 ``(p256dh, auth)``。"""
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return b64url(public), b64url(b"0123456789abcdef")


class InMemorySubscriptionRepository:
    """实现 ``SubscriptionRepository``；存取都做深拷贝，和数据库一样需要显式 save。"""

    def __init__(self) -> None:
        self.items: dict[int, PushSubscription] = {}
        self._next_id = 1

    async def add(self, subscription: PushSubscription) -> PushSubscription:
        stored = copy.deepcopy(subscription)
        stored.id = self._next_id
        self._next_id += 1
        self.items[stored.id] = stored
        return copy.deepcopy(stored)

    async def get(self, subscription_id: SubscriptionId) -> PushSubscription:
        found = await self.find(subscription_id)
        if found is None:
            raise PushSubscriptionNotFoundError(subscription_id)
        return found

    async def find(self, subscription_id: SubscriptionId) -> PushSubscription | None:
        item = self.items.get(subscription_id)
        return None if item is None else copy.deepcopy(item)

    async def get_by_endpoint(
        self, endpoint: str, *, for_update: bool = False
    ) -> PushSubscription | None:
        for item in self.items.values():
            if item.endpoint == endpoint:
                return copy.deepcopy(item)
        return None

    async def list_all(self) -> list[PushSubscription]:
        return [copy.deepcopy(s) for _, s in sorted(self.items.items())]

    async def list_by_ids(self, ids: Sequence[SubscriptionId]) -> list[PushSubscription]:
        return [copy.deepcopy(self.items[i]) for i in sorted(set(ids)) if i in self.items]

    async def save(self, subscription: PushSubscription) -> None:
        assert subscription.id is not None
        self.items[subscription.id] = copy.deepcopy(subscription)

    async def delete(self, subscription_id: SubscriptionId) -> bool:
        return self.items.pop(subscription_id, None) is not None

    async def delete_all(self) -> int:
        count = len(self.items)
        self.items.clear()
        return count

    async def count(self) -> int:
        return len(self.items)

    async def oldest_for_eviction(self, exclude: SubscriptionId) -> PushSubscription | None:
        candidates = [s for s in self.items.values() if s.id != exclude]
        if not candidates:
            return None
        candidates.sort(key=lambda s: (s.last_ok_at is not None, s.last_ok_at, s.id))
        return copy.deepcopy(candidates[0])


class MemoryNotificationsUow(InMemoryUnitOfWork):
    """挂上内存版订阅仓储。"""

    def __init__(self) -> None:
        super().__init__()
        self.subscriptions = InMemorySubscriptionRepository()


@dataclass
class SentPush:
    """``FakePushSender`` 记下的一次发送。"""

    endpoint: str
    payload: bytes
    vapid: VapidKeys
    ttl: int
    urgency: Urgency
    topic: str | None


def ok_result() -> PushResult:
    """推送成功。"""
    return PushResult(ok=True, status_code=201, gone=False, retry_after=None, error=None)


def http_error(status: int, retry_after: float | None = None) -> PushResult:
    """推送服务返回的错误。"""
    return PushResult(
        ok=False,
        status_code=status,
        gone=status in (404, 410),
        retry_after=retry_after,
        error=f"{status} error",
    )


@dataclass
class FakePushSender:
    """按 endpoint 编排答复（依次取，取完后一直用最后一个；没编排的一律成功）。"""

    scripts: dict[str, list[PushResult]] = field(default_factory=dict)
    sent: list[SentPush] = field(default_factory=list)
    delay: float = 0.0
    in_flight: int = 0
    max_in_flight: int = 0

    def script(self, endpoint: str, *results: PushResult) -> None:
        self.scripts[endpoint] = list(results)

    async def send(
        self,
        subscription: PushSubscription,
        payload: bytes,
        *,
        vapid: VapidKeys,
        ttl: int,
        urgency: Urgency,
        topic: str | None,
    ) -> PushResult:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            self.sent.append(SentPush(subscription.endpoint, payload, vapid, ttl, urgency, topic))
            queue = self.scripts.get(subscription.endpoint)
            if not queue:
                return ok_result()
            return queue.pop(0) if len(queue) > 1 else queue[0]
        finally:
            self.in_flight -= 1


TEST_VAPID = VapidKeys(public_key="pub", private_key="priv", subject="mailto:test@example.com")


class FakeVapidStore:
    """固定密钥；``configured=False`` 时模拟没配置 subject。"""

    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.regenerated = 0

    async def get_or_create(self) -> VapidKeys:
        if not self.configured:
            raise PushNotConfiguredError()
        return TEST_VAPID

    async def regenerate(self) -> VapidKeys:
        if not self.configured:
            raise PushNotConfiguredError()
        self.regenerated += 1
        return TEST_VAPID


@dataclass
class FakeSleep:
    """记下重试等待的秒数，不真的等。"""

    delays: list[float] = field(default_factory=list)

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


class AllowAllGuard:
    """不做检查的 endpoint 检查。"""

    async def check(self, endpoint: str) -> None:
        return None


def public_resolver(address: str = "142.250.72.10") -> Callable[[str, int], Awaitable[list[str]]]:
    """假的 DNS 解析：任何域名都解析到给定的公网地址。"""

    async def resolve(host: str, port: int) -> list[str]:
        return [address]

    return resolve
