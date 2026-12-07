"""把载荷发给一组订阅：并发、重试、写回订阅状态、清理失效订阅、写事件。

``SendNotification`` 和 ``SendTestNotification`` 共用。发送在事务外进行（事务内不调用外部 HTTP），
发完再开一个事务写回结果。
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass

from ..domain.model import (
    DeliveryReport,
    DeliveryResult,
    PushSubscription,
    SubscriptionId,
    VapidKeys,
)
from .ports import Clock, PushResult, PushSender, Sleep, UnitOfWorkFactory, Urgency

logger = logging.getLogger(__name__)

RETRY_DELAYS: tuple[float, ...] = (1.0, 3.0)
"""429、5xx、网络错误时最多再试两次的默认间隔（秒）。"""
MAX_RETRY_AFTER = 5.0
"""服务端给的 Retry-After 最多等这么久。"""
DEFAULT_CONCURRENCY = 5

SUBJECT_TYPE = "push_subscription"


@dataclass(frozen=True)
class Envelope:
    """发给某个订阅的一份载荷。"""

    subscription: PushSubscription
    payload: bytes


@dataclass(frozen=True)
class SendOptions:
    """Web Push 协议头：TTL、Urgency、Topic。"""

    ttl: int
    urgency: Urgency
    topic: str | None


def _retryable(result: PushResult) -> bool:
    if result.ok or result.gone:
        return False
    code = result.status_code
    return code is None or code == 429 or code >= 500


class PushDispatcher:
    """发送并写回结果。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        sender: PushSender,
        clock: Clock,
        *,
        sleep: Sleep | None = None,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> None:
        self._uow = uow
        self._sender = sender
        self._clock = clock
        self._sleep: Sleep = sleep or asyncio.sleep
        self._concurrency = concurrency

    async def load_targets(
        self, subscription_ids: Sequence[SubscriptionId] | None
    ) -> list[PushSubscription]:
        """读出目标订阅（单独的读事务）；``None`` 表示全部。"""
        async with self._uow() as uow:
            if subscription_ids is None:
                return await uow.subscriptions.list_all()
            return await uow.subscriptions.list_by_ids(subscription_ids)

    async def record_no_target(self, *, kind: str, tag: str, subject_id: str) -> DeliveryReport:
        """没有任何订阅：不报错，写一条 ``notifications.push.failed``。"""
        report = DeliveryReport(0, 0, 0)
        async with self._uow() as uow:
            await uow.events.append(
                "notifications.push.failed",
                SUBJECT_TYPE,
                subject_id,
                _event_data(kind, tag, report, reason="no_subscription"),
            )
            await uow.commit()
        return report

    async def dispatch(
        self,
        envelopes: Sequence[Envelope],
        vapid: VapidKeys,
        options: SendOptions,
        *,
        kind: str,
        tag: str,
        subject_id: str,
    ) -> DeliveryReport:
        """并发发送（上限 ``concurrency``），然后一个事务写回所有订阅的状态和一条汇总事件。"""
        if not envelopes:
            return await self.record_no_target(kind=kind, tag=tag, subject_id=subject_id)
        limiter = asyncio.Semaphore(self._concurrency)

        async def send_one(envelope: Envelope) -> PushResult:
            async with limiter:
                return await self._send_with_retry(envelope, vapid, options)

        outcomes = await asyncio.gather(*(send_one(e) for e in envelopes))
        now = self._clock.now()
        results: list[DeliveryResult] = []
        async with self._uow() as uow:
            for envelope, outcome in zip(envelopes, outcomes, strict=True):
                sub_id = envelope.subscription.id
                if sub_id is None:  # pragma: no cover  读出来的订阅一定有 ID
                    continue
                current = await uow.subscriptions.find(sub_id)
                if outcome.gone:
                    if current is not None:
                        await uow.subscriptions.delete(sub_id)
                        await uow.events.append(
                            "notifications.subscription.removed",
                            SUBJECT_TYPE,
                            str(sub_id),
                            {
                                "subscriptionId": str(sub_id),
                                "deviceLabel": current.device_label,
                                "reason": "gone",
                            },
                        )
                    results.append(DeliveryResult(sub_id, False, True, outcome.error))
                    continue
                if current is not None:
                    if outcome.ok:
                        current.record_success(now)
                    else:
                        current.record_failure(now, outcome.error or "推送失败")
                    await uow.subscriptions.save(current)
                if outcome.ok:
                    results.append(DeliveryResult(sub_id, True, False, None))
                else:
                    if outcome.status_code in (401, 403):
                        logger.error(
                            "推送被拒绝（状态 %s），通常是 VAPID 配置问题: %s",
                            outcome.status_code,
                            outcome.error,
                        )
                    results.append(DeliveryResult(sub_id, False, False, outcome.error))
            report = DeliveryReport(
                delivered=sum(1 for r in results if r.ok),
                failed=sum(1 for r in results if not r.ok and not r.removed),
                removed=sum(1 for r in results if r.removed),
                results=tuple(results),
            )
            await uow.events.append(
                "notifications.push.sent" if report.delivered else "notifications.push.failed",
                SUBJECT_TYPE,
                subject_id,
                _event_data(kind, tag, report),
            )
            await uow.commit()
        return report

    async def _send_with_retry(
        self, envelope: Envelope, vapid: VapidKeys, options: SendOptions
    ) -> PushResult:
        attempt = 0
        while True:
            result = await self._sender.send(
                envelope.subscription,
                envelope.payload,
                vapid=vapid,
                ttl=options.ttl,
                urgency=options.urgency,
                topic=options.topic,
            )
            if not _retryable(result) or attempt >= len(RETRY_DELAYS):
                return result
            delay = RETRY_DELAYS[attempt]
            if result.retry_after is not None:
                delay = min(max(result.retry_after, 0.0), MAX_RETRY_AFTER)
            attempt += 1
            await self._sleep(delay)


def _event_data(
    kind: str, tag: str, report: DeliveryReport, *, reason: str | None = None
) -> dict[str, object]:
    data: dict[str, object] = {
        "kind": kind,
        "tag": tag,
        "delivered": report.delivered,
        "failed": report.failed,
        "removed": report.removed,
    }
    if reason is not None:
        data["reason"] = reason
    return data
