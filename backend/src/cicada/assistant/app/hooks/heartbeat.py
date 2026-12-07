"""``HeartbeatHook``（order 0）：每一步开始时更新 ``turns.heartbeat_at`` 和步数。

另外 ``TurnSupervisor`` 每 30 秒也会更新一次心跳（模型长时间思考时）。
"""

import logging

from ..kernel.context import TurnContext
from ..kernel.hooks import AgentHook
from ..ports import Clock, UnitOfWorkFactory

logger = logging.getLogger(__name__)


class HeartbeatHook(AgentHook):
    """每一步写一次心跳。"""

    name = "heartbeat"
    order = 0

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def before_step(self, turn: TurnContext, step: int) -> None:
        """更新心跳和步数（失败只记日志）。"""
        try:
            async with self._uow() as uow:
                await uow.turns.heartbeat(turn.turn_id, self._clock.now(), step)
                await uow.commit()
        except Exception:
            logger.warning("更新轮次 %s 的心跳失败", turn.turn_id, exc_info=True)
