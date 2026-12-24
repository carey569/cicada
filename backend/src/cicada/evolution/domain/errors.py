"""evolution 领域异常（自进化详细设计 §5）。"""

from collections.abc import Sequence


class EvolutionDomainError(Exception):
    """evolution 领域异常基类。"""


class InvalidEvolutionError(EvolutionDomainError):
    """参数不合法。"""


class FeedbackTargetNotFoundError(EvolutionDomainError):
    """反馈对象不存在。"""


class GuidelineNotFoundError(EvolutionDomainError):
    """准则不存在。"""

    def __init__(self, guideline_id: int) -> None:
        super().__init__(f"准则 {guideline_id} 不存在")
        self.guideline_id = guideline_id


class GuidelineLimitExceededError(EvolutionDomainError):
    """生效中的准则达到上限（30 条）。"""

    def __init__(self, limit: int) -> None:
        super().__init__(f"生效中的准则已达上限（{limit} 条），请先停用不再需要的准则")
        self.limit = limit


class EvolutionNotFoundError(EvolutionDomainError):
    """进化日志条目不存在。"""

    def __init__(self, evolution_id: int) -> None:
        super().__init__(f"进化日志 {evolution_id} 不存在")
        self.evolution_id = evolution_id


class EvolutionNotRollbackableError(EvolutionDomainError):
    """该进化日志条目不能回滚。"""

    def __init__(self, evolution_id: int, reason: str = "只有已生效的变更才能回滚") -> None:
        super().__init__(reason)
        self.evolution_id = evolution_id


class EvolutionRollbackConflictError(EvolutionDomainError):
    """同一目标之后还有已生效的变更，必须先按倒序回滚它们。"""

    def __init__(self, evolution_id: int, blocking_ids: Sequence[int]) -> None:
        ids = [str(i) for i in blocking_ids]
        super().__init__(f"需先回滚更新的变更：{', '.join(ids)}")
        self.evolution_id = evolution_id
        self.blocking_ids = tuple(ids)


class EvolutionNotProposedError(EvolutionDomainError):
    """该进化日志条目不是待确认（proposed）状态。"""

    def __init__(self, evolution_id: int) -> None:
        super().__init__(f"进化日志 {evolution_id} 不是待确认提议")
        self.evolution_id = evolution_id


class ReflectionNotFoundError(EvolutionDomainError):
    """回顾记录不存在。"""

    def __init__(self, reflection_id: int) -> None:
        super().__init__(f"回顾 {reflection_id} 不存在")
        self.reflection_id = reflection_id
