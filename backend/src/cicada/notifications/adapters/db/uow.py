"""notifications 的 UnitOfWork。"""

from sqlalchemy.ext.asyncio import AsyncSession

from cicada.platform.db import SqlAlchemyUnitOfWork

from .repository import SqlSubscriptionRepository


class NotificationsUnitOfWork(SqlAlchemyUnitOfWork):
    """挂上订阅仓储；事件日志用平台的 ``uow.events``。"""

    subscriptions: SqlSubscriptionRepository

    def _bind_repositories(self, session: AsyncSession) -> None:
        self.subscriptions = SqlSubscriptionRepository(session)
