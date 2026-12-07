"""用例：更换 VAPID 密钥（``cicada rotate-vapid``）。旧订阅全部失效，需要在各设备上重新开启推送。"""

from .dispatch import SUBJECT_TYPE
from .ports import UnitOfWorkFactory, VapidKeyStore


class RotateVapidKeys:
    """生成新密钥并清空全部订阅，返回删除的订阅数。"""

    def __init__(self, uow: UnitOfWorkFactory, vapid: VapidKeyStore) -> None:
        self._uow = uow
        self._vapid = vapid

    async def __call__(self) -> int:
        """执行。

        Raises:
            PushNotConfiguredError: 没有可用的 VAPID subject。
        """
        await self._vapid.regenerate()
        async with self._uow() as uow:
            removed = await uow.subscriptions.delete_all()
            await uow.events.append(
                "notifications.subscription.removed",
                SUBJECT_TYPE,
                "all",
                {"reason": "vapid_rotated", "count": removed},
            )
            await uow.commit()
        return removed
