"""assistant 领域异常 → (HTTP 状态, 错误码)。SSE ``error`` 事件的错误码也在这里登记。

- ``MODEL_UNAVAILABLE``：会话绑定的模型已经不可用（发消息前发现时 503；运行中发现时作为 SSE ``error``）。
- ``TURN_CANCELLED``：只出现在 SSE ``error`` 事件和轮次详情的 ``error.code`` 里（用户点了「停止」）。
- ``ModelRequestError``、``TurnBudgetExceededError`` 只在流开始后出现，SSE ``error`` 里是 ``INTERNAL``。
"""

from cicada.assistant.domain.errors import (
    ApprovalNotFoundError,
    ConversationNotFoundError,
    DuplicateTurnError,
    InvalidMessageError,
    ModelUnavailableError,
    TurnCancelledError,
    TurnInProgressError,
    TurnNotFoundError,
)

ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    ConversationNotFoundError: (404, "CONVERSATION_NOT_FOUND"),
    TurnNotFoundError: (404, "TURN_NOT_FOUND"),
    InvalidMessageError: (400, "INVALID_ARGUMENT"),
    ModelUnavailableError: (503, "MODEL_UNAVAILABLE"),
    TurnInProgressError: (409, "TURN_IN_PROGRESS"),
    DuplicateTurnError: (409, "CONFLICT"),
    TurnCancelledError: (409, "TURN_CANCELLED"),
    ApprovalNotFoundError: (409, "APPROVAL_NOT_PENDING"),
}
