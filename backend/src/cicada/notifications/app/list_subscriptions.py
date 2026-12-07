"""用例：列出已订阅的设备。"""

from .ports import UnitOfWorkFactory
from .views import SubscriptionView, to_view


class ListSubscriptions:
    """全部订阅（最多几十条，不在数据库里分页）。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self) -> list[SubscriptionView]:
        """按创建先后返回。"""
        async with self._uow() as uow:
            return [to_view(s) for s in await uow.subscriptions.list_all()]
