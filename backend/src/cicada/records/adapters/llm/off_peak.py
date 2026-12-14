"""``OffPeakPlanner`` 的实现：按 ``vision`` 角色绑定的模型的价格表判断高峰（``config/models.yaml``）。"""

from datetime import datetime

from cicada.platform.llm.router import ModelRouter


class VisionOffPeakPlanner:
    """识别图片用的模型的非高峰时刻。"""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    def next_off_peak(self, at: datetime) -> datetime:
        """从 ``at`` 起最早的非高峰时刻。"""
        info = self._router.chat("vision").info
        return self._router.prices.next_off_peak(info.provider, info.model, at)
