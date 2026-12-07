"""assistant 的 UnitOfWork。"""

from sqlalchemy.ext.asyncio import AsyncSession

from cicada.platform.db import SqlAlchemyUnitOfWork

from .repository import SqlConversationRepository, SqlMessageRepository, SqlTurnRepository


class AssistantUnitOfWork(SqlAlchemyUnitOfWork):
    """挂上会话、轮次、会话日志仓储。"""

    conversations: SqlConversationRepository
    turns: SqlTurnRepository
    messages: SqlMessageRepository

    def _bind_repositories(self, session: AsyncSession) -> None:
        self.conversations = SqlConversationRepository(session)
        self.turns = SqlTurnRepository(session)
        self.messages = SqlMessageRepository(session)
