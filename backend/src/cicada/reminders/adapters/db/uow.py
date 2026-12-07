"""reminders 的 UnitOfWork。"""

from sqlalchemy.ext.asyncio import AsyncSession

from cicada.platform.db import SqlAlchemyUnitOfWork

from .repository import SqlReminderRepository


class RemindersUnitOfWork(SqlAlchemyUnitOfWork):
    """挂上提醒仓储；事件日志用平台的 ``uow.events``（同一事务）。"""

    reminders: SqlReminderRepository

    def _bind_repositories(self, session: AsyncSession) -> None:
        self.reminders = SqlReminderRepository(session)
