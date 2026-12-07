"""用例：最近一个要处理的提醒时间，worker 用它和其它来源取最小值作为睡眠截止时间。"""

from datetime import datetime

from .ports import UnitOfWorkFactory


class NextDueTime:
    """``min(next_fire_at) WHERE status = 'active'``（走部分索引）。

    补投不参与截止时间计算：pending 只会在崩溃后出现，而 worker 启动时一定会先跑一轮
    ``FireDueReminders``。
    """

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self) -> datetime | None:
        """执行。"""
        async with self._uow() as uow:
            return await uow.reminders.next_fire_at()
