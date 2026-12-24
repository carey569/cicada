"""evolution 的 UnitOfWork。"""

from sqlalchemy.ext.asyncio import AsyncSession

from cicada.platform.db import SqlAlchemyUnitOfWork

from .repository import (
    SqlEvolutionRepository,
    SqlFeedbackRepository,
    SqlGuidelineRepository,
    SqlReflectionRepository,
)


class EvolutionUnitOfWork(SqlAlchemyUnitOfWork):
    """挂上反馈、准则、进化日志和回顾仓储。"""

    feedback: SqlFeedbackRepository
    guidelines: SqlGuidelineRepository
    evolutions: SqlEvolutionRepository
    reflections: SqlReflectionRepository

    def _bind_repositories(self, session: AsyncSession) -> None:
        self.feedback = SqlFeedbackRepository(session)
        self.guidelines = SqlGuidelineRepository(session)
        self.evolutions = SqlEvolutionRepository(session)
        self.reflections = SqlReflectionRepository(session)
