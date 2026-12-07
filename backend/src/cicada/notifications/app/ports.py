"""notifications 的端口：订阅仓储、推送发送、VAPID 密钥、endpoint 安全检查、时钟、事件日志、事务。"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, Self

from ..domain.model import PushSubscription, SubscriptionId, VapidKeys

type Urgency = Literal["very-low", "low", "normal", "high"]
type Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class PushResult:
    """推送服务对一次发送的答复（适配器把第三方异常都转换成它，不往外抛）。

    Attributes:
        ok: 2xx。
        status_code: HTTP 状态；网络错误、超时时为 None。
        gone: 404 / 410，订阅已失效。
        retry_after: 429 / 5xx 时服务端给的等待秒数。
        error: 给人看的失败原因。
    """

    ok: bool
    status_code: int | None
    gone: bool
    retry_after: float | None
    error: str | None


class PushSender(Protocol):
    """向一个订阅发送一条加密的 Web Push。"""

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
        """发送；任何失败都体现在返回值里。"""
        ...


class VapidKeyStore(Protocol):
    """VAPID 密钥的存取。"""

    async def get_or_create(self) -> VapidKeys:
        """取密钥；第一次调用时生成并保存（并发时以先保存的为准）。

        Raises:
            PushNotConfiguredError: 没有可用的 subject。
        """
        ...

    async def regenerate(self) -> VapidKeys:
        """生成新密钥并覆盖旧的（旧订阅会全部失效）。"""
        ...


class EndpointGuard(Protocol):
    """订阅 endpoint 的安全检查：服务端会向它发 POST，不检查就成了 SSRF 入口。"""

    async def check(self, endpoint: str) -> None:
        """不允许时抛 ``InvalidPushEndpointError``。"""
        ...


class SubscriptionRepository(Protocol):
    """``push_subscriptions`` 表。"""

    async def add(self, subscription: PushSubscription) -> PushSubscription:
        """插入并返回带 ID 的订阅。"""
        ...

    async def get(self, subscription_id: SubscriptionId) -> PushSubscription:
        """按 ID 取；不存在抛 ``PushSubscriptionNotFoundError``。"""
        ...

    async def find(self, subscription_id: SubscriptionId) -> PushSubscription | None:
        """按 ID 取；不存在返回 None。"""
        ...

    async def get_by_endpoint(
        self, endpoint: str, *, for_update: bool = False
    ) -> PushSubscription | None:
        """按 endpoint 取。"""
        ...

    async def list_all(self) -> list[PushSubscription]:
        """全部订阅，按创建先后排序。"""
        ...

    async def list_by_ids(self, ids: Sequence[SubscriptionId]) -> list[PushSubscription]:
        """按 ID 取多个（不存在的忽略）。"""
        ...

    async def save(self, subscription: PushSubscription) -> None:
        """保存修改。"""
        ...

    async def delete(self, subscription_id: SubscriptionId) -> bool:
        """删除；返回是否存在过。"""
        ...

    async def delete_all(self) -> int:
        """删除全部，返回条数。"""
        ...

    async def count(self) -> int:
        """订阅总数。"""
        ...

    async def oldest_for_eviction(self, exclude: SubscriptionId) -> PushSubscription | None:
        """超过上限时要删除的那一条：``last_ok_at`` 最早的（从没成功过的排最前）。"""
        ...


class Clock(Protocol):
    """时钟。"""

    def now(self) -> datetime:
        """带时区的 UTC 时间。"""
        ...


class EventLog(Protocol):
    """事件日志（与业务数据同一事务）。"""

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件。"""
        ...


class UnitOfWork(Protocol):
    """一次事务。"""

    @property
    def subscriptions(self) -> SubscriptionRepository:
        """订阅仓储。"""
        ...

    @property
    def events(self) -> EventLog:
        """事件日志。"""
        ...

    async def __aenter__(self) -> Self:
        """开始事务。"""
        ...

    async def __aexit__(self, *exc_info: object) -> None:
        """未提交的修改全部回滚。"""
        ...

    async def commit(self) -> None:
        """提交。"""
        ...


type UnitOfWorkFactory = Callable[[], UnitOfWork]
