"""memory 的 UnitOfWork。"""

from sqlalchemy.ext.asyncio import AsyncSession

from cicada.platform.db import SqlAlchemyUnitOfWork

from .repository import SqlMemoryCursorRepository, SqlMemoryRepository, SqlProfileRepository


class MemoryUnitOfWork(SqlAlchemyUnitOfWork):
    """挂上记忆、游标和画像仓储。"""

    memories: SqlMemoryRepository
    cursors: SqlMemoryCursorRepository
    profiles: SqlProfileRepository

    def _bind_repositories(self, session: AsyncSession) -> None:
        self.memories = SqlMemoryRepository(session)
        self.cursors = SqlMemoryCursorRepository(session)
        self.profiles = SqlProfileRepository(session)
