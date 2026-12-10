"""用例 ``ResolveApproval``：用户对一条确认点了「允许 / 不允许」（详细设计 §5.5）。

确认只存在于运行这一轮的 API 进程内存里（``TurnSupervisor``）；找不到时说明已经处理过、已经超时，
或者那一轮已经结束。
"""

from typing import Protocol

from ..domain.errors import ApprovalNotFoundError
from ..domain.model import ConversationId, TurnId
from .kernel.approvals import ApprovalOutcome


class ApprovalInbox(Protocol):
    """本进程里正在等待的确认（由 ``TurnSupervisor`` 实现）。"""

    def resolve_approval(
        self, conversation_id: ConversationId, turn_id: TurnId, call_id: str, allow: bool
    ) -> bool:
        """交给正在等待的那一轮；找不到时返回 False。"""
        ...


class ResolveApproval:
    """回应一条确认。"""

    def __init__(self, inbox: ApprovalInbox) -> None:
        self._inbox = inbox

    def __call__(
        self, conversation_id: ConversationId, turn_id: TurnId, call_id: str, allow: bool
    ) -> ApprovalOutcome:
        """执行，返回记下的结果。

        Raises:
            ApprovalNotFoundError: 已经处理过、已经超时，或者那一轮已经结束。
        """
        if not self._inbox.resolve_approval(conversation_id, turn_id, call_id, allow):
            raise ApprovalNotFoundError(call_id)
        return ApprovalOutcome.ALLOWED if allow else ApprovalOutcome.DENIED
