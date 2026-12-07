"""用例：订阅推送（按 endpoint upsert）。"""

from dataclasses import dataclass
from datetime import datetime

from ..domain.model import PushSubscription
from .dispatch import SUBJECT_TYPE
from .ports import Clock, EndpointGuard, UnitOfWorkFactory
from .views import SubscriptionView, to_view

DEFAULT_MAX_SUBSCRIPTIONS = 20


@dataclass(frozen=True)
class SubscribeCommand:
    """浏览器 ``PushSubscription.toJSON()`` 的内容加设备信息。"""

    endpoint: str
    p256dh: str
    auth: str
    expiration_time: datetime | None = None
    user_agent: str | None = None
    device_label: str | None = None


@dataclass(frozen=True)
class SubscribeResult:
    """订阅结果；``created`` 为 False 表示这个 endpoint 之前就订阅过（只更新了密钥等）。"""

    subscription: SubscriptionView
    created: bool


class Subscribe:
    """订阅推送：endpoint 安全检查 → upsert → 超过上限时删掉最久没成功的一条。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        guard: EndpointGuard,
        clock: Clock,
        *,
        max_subscriptions: int = DEFAULT_MAX_SUBSCRIPTIONS,
    ) -> None:
        self._uow = uow
        self._guard = guard
        self._clock = clock
        self._max = max_subscriptions

    async def __call__(self, cmd: SubscribeCommand) -> SubscribeResult:
        """执行。

        Raises:
            InvalidPushEndpointError: endpoint 不是 https 或指向不允许的地址。
            InvalidSubscriptionError: 密钥格式不对。
        """
        await self._guard.check(cmd.endpoint)  # 可能做 DNS 解析，放在事务外
        now = self._clock.now()
        async with self._uow() as uow:
            existing = await uow.subscriptions.get_by_endpoint(cmd.endpoint, for_update=True)
            if existing is not None:
                existing.refresh(
                    p256dh=cmd.p256dh,
                    auth=cmd.auth,
                    expiration_time=cmd.expiration_time,
                    user_agent=cmd.user_agent,
                    device_label=cmd.device_label,
                    now=now,
                )
                await uow.subscriptions.save(existing)
                await uow.commit()
                return SubscribeResult(to_view(existing), created=False)

            added = await uow.subscriptions.add(
                PushSubscription.new(
                    endpoint=cmd.endpoint,
                    p256dh=cmd.p256dh,
                    auth=cmd.auth,
                    expiration_time=cmd.expiration_time,
                    user_agent=cmd.user_agent,
                    device_label=cmd.device_label,
                    now=now,
                )
            )
            if added.id is None:  # pragma: no cover  仓储保证插入后有 ID
                raise RuntimeError("插入订阅后没有拿到 ID")
            await uow.events.append(
                "notifications.subscription.created",
                SUBJECT_TYPE,
                str(added.id),
                {"subscriptionId": str(added.id), "deviceLabel": added.device_label},
            )
            while await uow.subscriptions.count() > self._max:
                victim = await uow.subscriptions.oldest_for_eviction(exclude=added.id)
                if victim is None or victim.id is None:
                    break
                await uow.subscriptions.delete(victim.id)
                await uow.events.append(
                    "notifications.subscription.removed",
                    SUBJECT_TYPE,
                    str(victim.id),
                    {
                        "subscriptionId": str(victim.id),
                        "deviceLabel": victim.device_label,
                        "reason": "limit",
                    },
                )
            await uow.commit()
            return SubscribeResult(to_view(added), created=True)
