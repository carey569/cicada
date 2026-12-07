"""用例 ``CancelTurn``：停止生成（共用约定第 11 节第 3 条）。

先在数据库里把轮次标为 ``cancelled``（以数据库为准：即使运行它的进程已经不在，状态也正确，
同一会话随即可以发下一条），再通知本进程里运行它的后台任务停下。该轮整轮不进入后续上下文。
已经结束的轮次直接返回当前状态（「停止」和「完成」同时发生时不报错）。
"""

from typing import Protocol

from ..domain.errors import TurnNotFoundError
from ..domain.model import ConversationId, Turn, TurnId
from .ports import Clock, UnitOfWorkFactory


class RunningTurns(Protocol):
    """本进程里正在运行的轮次（由 ``TurnSupervisor`` 实现）。"""

    async def cancel(self, turn_id: TurnId) -> bool:
        """停止并等它收尾；返回是否找到了它。"""
        ...


class CancelTurn:
    """停止一轮。"""

    def __init__(self, uow: UnitOfWorkFactory, running: RunningTurns, clock: Clock) -> None:
        self._uow = uow
        self._running = running
        self._clock = clock

    async def __call__(self, conversation_id: ConversationId, turn_id: TurnId) -> Turn:
        """执行，返回轮次的最新状态。

        Raises:
            ConversationNotFoundError: 会话不存在。
            TurnNotFoundError: 轮次不存在或不属于这个会话。
        """
        async with self._uow() as uow:
            await uow.conversations.get(conversation_id)
            turn = await uow.turns.get(turn_id, for_update=True)
            if turn.conversation_id != conversation_id:
                raise TurnNotFoundError(turn_id)
            cancelled = turn.cancel(self._clock.now())
            if cancelled:
                await uow.turns.save(turn)
                await uow.commit()
        if cancelled:
            await self._running.cancel(turn_id)
            async with self._uow() as uow:
                turn = await uow.turns.get(turn_id)
        return turn
