"""evolution 错误码登记（自进化详细设计 §5）。"""

from fastapi import status

from cicada.evolution.domain.errors import (
    EvolutionNotFoundError,
    EvolutionNotProposedError,
    EvolutionNotRollbackableError,
    EvolutionRollbackConflictError,
    FeedbackTargetNotFoundError,
    GuidelineLimitExceededError,
    GuidelineNotFoundError,
    InvalidEvolutionError,
    ReflectionNotFoundError,
)

ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    InvalidEvolutionError: (status.HTTP_400_BAD_REQUEST, "INVALID_ARGUMENT"),
    FeedbackTargetNotFoundError: (status.HTTP_404_NOT_FOUND, "FEEDBACK_TARGET_NOT_FOUND"),
    GuidelineNotFoundError: (status.HTTP_404_NOT_FOUND, "GUIDELINE_NOT_FOUND"),
    GuidelineLimitExceededError: (status.HTTP_409_CONFLICT, "GUIDELINE_LIMIT_EXCEEDED"),
    EvolutionNotFoundError: (status.HTTP_404_NOT_FOUND, "EVOLUTION_NOT_FOUND"),
    EvolutionNotRollbackableError: (status.HTTP_409_CONFLICT, "EVOLUTION_NOT_ROLLBACKABLE"),
    EvolutionRollbackConflictError: (status.HTTP_409_CONFLICT, "EVOLUTION_ROLLBACK_CONFLICT"),
    EvolutionNotProposedError: (status.HTTP_409_CONFLICT, "EVOLUTION_NOT_PROPOSED"),
    ReflectionNotFoundError: (status.HTTP_404_NOT_FOUND, "NOT_FOUND"),
}
