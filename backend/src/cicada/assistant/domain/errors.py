"""assistant 领域异常。错误码在 ``adapters/api/errors.py`` 登记。"""


class AssistantError(Exception):
    """assistant 领域异常的基类。"""


class ConversationNotFoundError(AssistantError):
    """会话不存在或已删除。"""

    def __init__(self, conversation_id: int) -> None:
        super().__init__(f"会话 {conversation_id} 不存在")
        self.conversation_id = conversation_id


class TurnNotFoundError(AssistantError):
    """轮次不存在，或者不属于这个会话。"""

    def __init__(self, turn_id: int) -> None:
        super().__init__(f"轮次 {turn_id} 不存在")
        self.turn_id = turn_id


class TurnInProgressError(AssistantError):
    """同一会话已经有一轮正在进行。"""

    def __init__(self, conversation_id: int) -> None:
        super().__init__("上一个问题还在回答中，请稍后再发")
        self.conversation_id = conversation_id


class DuplicateTurnError(AssistantError):
    """同一个 ``Idempotency-Key`` 已经发起过一轮；``details`` 带已有的 ``turnId``。"""

    def __init__(self, turn_id: int) -> None:
        super().__init__("这条消息已经发送过")
        self.turn_id = turn_id
        self.details = {"turnId": str(turn_id)}


class ModelUnavailableError(AssistantError):
    """会话绑定的模型不可用（已下线、配置已更换，或重试后仍然调用失败）。"""

    def __init__(self, message: str = "模型暂时不可用，请稍后重试或新建对话") -> None:
        super().__init__(message)


class ContextTooLongError(AssistantError):
    """模型报告输入超过上下文长度：本轮失败，历史起点前移到最近几轮后由用户重试。"""

    def __init__(self, message: str = "对话太长了，已经只保留最近几轮，请重新发送") -> None:
        super().__init__(message)


class ModelRequestError(AssistantError):
    """模型拒绝了请求（400 一类）：通常是程序缺陷，本轮按内部错误失败。"""


class TurnNotRunningError(AssistantError):
    """轮次已经结束，不能再推进。"""

    def __init__(self, turn_id: int | None) -> None:
        super().__init__(f"轮次 {turn_id} 已经结束")
        self.turn_id = turn_id


class TurnCancelledError(AssistantError):
    """轮次被用户停止（SSE ``error`` 事件的错误码 ``TURN_CANCELLED``）。"""

    def __init__(self) -> None:
        super().__init__("已停止生成")


class TurnBudgetExceededError(AssistantError):
    """本轮累计 token 超过单轮上限（防止失控）。"""


class InvalidMessageError(AssistantError):
    """用户消息为空或过长。"""


class ApprovalNotFoundError(AssistantError):
    """要回应的确认不存在：已经处理过、已经超时，或者那一轮已经结束。"""

    def __init__(self, call_id: str) -> None:
        super().__init__("这个确认已经处理过或已经过期")
        self.call_id = call_id
