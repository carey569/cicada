"""``SubscriptionRepository`` 的 SQLAlchemy 实现。"""

from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.notifications.domain.errors import PushSubscriptionNotFoundError
from cicada.notifications.domain.model import PushSubscription, SubscriptionId

from .models import PushSubscriptionRow

_FIELDS = (
    "endpoint",
    "p256dh",
    "auth",
    "expiration_time",
    "user_agent",
    "device_label",
    "failure_count",
    "last_ok_at",
    "last_error_at",
    "last_error",
)


def _to_domain(row: PushSubscriptionRow) -> PushSubscription:
    return PushSubscription(
        id=row.id,
        endpoint=row.endpoint,
        p256dh=row.p256dh,
        auth=row.auth,
        expiration_time=row.expiration_time,
        user_agent=row.user_agent,
        device_label=row.device_label,
        failure_count=row.failure_count,
        last_ok_at=row.last_ok_at,
        last_error_at=row.last_error_at,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlSubscriptionRepository:
    """绑定在 UnitOfWork 的 session 上。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, subscription: PushSubscription) -> PushSubscription:
        """插入。"""
        row = PushSubscriptionRow(**{name: getattr(subscription, name) for name in _FIELDS})
        if subscription.created_at is not None:
            row.created_at = subscription.created_at
        if subscription.updated_at is not None:
            row.updated_at = subscription.updated_at
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return _to_domain(row)

    async def get(self, subscription_id: SubscriptionId) -> PushSubscription:
        """按 ID 取；不存在抛异常。"""
        found = await self.find(subscription_id)
        if found is None:
            raise PushSubscriptionNotFoundError(subscription_id)
        return found

    async def find(self, subscription_id: SubscriptionId) -> PushSubscription | None:
        """按 ID 取。"""
        row = await self._session.get(PushSubscriptionRow, subscription_id)
        return None if row is None else _to_domain(row)

    async def get_by_endpoint(
        self, endpoint: str, *, for_update: bool = False
    ) -> PushSubscription | None:
        """按 endpoint 取。"""
        stmt = select(PushSubscriptionRow).where(PushSubscriptionRow.endpoint == endpoint)
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return None if row is None else _to_domain(row)

    async def list_all(self) -> list[PushSubscription]:
        """全部订阅，按创建先后排序。"""
        rows = await self._session.scalars(
            select(PushSubscriptionRow).order_by(PushSubscriptionRow.id)
        )
        return [_to_domain(r) for r in rows]

    async def list_by_ids(self, ids: Sequence[SubscriptionId]) -> list[PushSubscription]:
        """按 ID 取多个。"""
        if not ids:
            return []
        rows = await self._session.scalars(
            select(PushSubscriptionRow)
            .where(PushSubscriptionRow.id.in_(list(ids)))
            .order_by(PushSubscriptionRow.id)
        )
        return [_to_domain(r) for r in rows]

    async def save(self, subscription: PushSubscription) -> None:
        """保存修改（只写有变化的列）。"""
        if subscription.id is None:
            raise ValueError("保存前订阅必须有 ID")
        row = await self._session.get(PushSubscriptionRow, subscription.id)
        if row is None:
            raise PushSubscriptionNotFoundError(subscription.id)
        for name in _FIELDS:
            setattr(row, name, getattr(subscription, name))
        if subscription.updated_at is not None:
            row.updated_at = subscription.updated_at
        await self._session.flush()

    async def delete(self, subscription_id: SubscriptionId) -> bool:
        """删除。"""
        result = await self._session.execute(
            delete(PushSubscriptionRow)
            .where(PushSubscriptionRow.id == subscription_id)
            .returning(PushSubscriptionRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def delete_all(self) -> int:
        """删除全部。"""
        result = await self._session.execute(
            delete(PushSubscriptionRow).returning(PushSubscriptionRow.id)
        )
        return len(result.all())

    async def count(self) -> int:
        """订阅总数。"""
        total = await self._session.scalar(select(func.count()).select_from(PushSubscriptionRow))
        return int(total or 0)

    async def oldest_for_eviction(self, exclude: SubscriptionId) -> PushSubscription | None:
        """``last_ok_at`` 最早的一条（从没成功过的排最前，再按创建先后）。"""
        row = await self._session.scalar(
            select(PushSubscriptionRow)
            .where(PushSubscriptionRow.id != exclude)
            .order_by(
                PushSubscriptionRow.last_ok_at.asc().nulls_first(), PushSubscriptionRow.id.asc()
            )
            .limit(1)
        )
        return None if row is None else _to_domain(row)
