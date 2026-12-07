"""``UsageHook``（order 20）：请求前检查本轮累计 token 是否超过单轮上限（防失控）。

本轮累计用量由 ``RunTurn`` 收尾时和轮次状态一起写入 ``turns.usage``（同一个事务）。
"""

from ...domain.errors import TurnBudgetExceededError
from ..kernel.context import TurnContext
from ..kernel.hooks import AgentHook
from ..ports import ModelRequest


class UsageHook(AgentHook):
    """单轮 token 上限。"""

    name = "usage"
    order = 20

    def __init__(self, budget_tokens: int) -> None:
        self._budget = budget_tokens

    async def before_request(self, turn: TurnContext, request: ModelRequest) -> None:
        """超过上限抛 ``TurnBudgetExceededError``，本轮按内部错误失败。"""
        if turn.turn.usage.total >= self._budget:
            raise TurnBudgetExceededError(
                f"本轮已用 {turn.turn.usage.total} token，超过单轮上限 {self._budget}"
            )
