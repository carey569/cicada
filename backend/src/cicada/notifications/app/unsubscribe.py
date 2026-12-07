"""用例：取消订阅（按 ID 删除）。"""

from ..domain.errors import PushSubscriptionNotFoundError
from ..domain.model import SubscriptionId
from .dispatch import SUBJECT_TYPE
from .ports import UnitOfWorkFactory


class Unsubscribe:
    """删除一个订阅。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, subscription_id: SubscriptionId) -> None:
        """执行。

        Raises:
            PushSubscriptionNotFoundError: 订阅不存在。
        """
        async with self._uow() as uow:
            existing = await uow.subscriptions.find(subscription_id)
            if existing is None:
                raise PushSubscriptionNotFoundError(subscription_id)
            await uow.subscriptions.delete(subscription_id)
            await uow.events.append(
                "notifications.subscription.removed",
                SUBJECT_TYPE,
                str(subscription_id),
                {
                    "subscriptionId": str(subscription_id),
                    "deviceLabel": existing.device_label,
                    "reason": "user",
                },
            )
            await uow.commit()
