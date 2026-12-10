"""工具调用前请用户确认（钩子返回 ``ask`` 时）：确认请求、结果，以及等待用户点按钮的 ``ApprovalGate``。

一轮里需要确认的调用由循环发出 ``ApprovalRequested`` 事件，然后在 ``ApprovalGate.wait`` 上等；用户在
界面上点「允许 / 不允许」时，接口经 ``TurnSupervisor`` 找到这一轮的 gate 调 ``resolve``。超时按不允许处理。
gate 在 API 进程的内存里：进程重启时这一轮本来就会被标为中断。
"""

import asyncio
from dataclasses import dataclass
from enum import StrEnum

from ...domain.privacy import SensitiveItem


@dataclass(frozen=True)
class ApprovalRequest:
    """要用户确认的内容。

    Attributes:
        question: 问用户的话，如「要把这个搜索词发给联网搜索吗？」。
        content: 实际要发出去的内容（完整展示，不用模型的转述）。
        items: 其中的个人信息（界面上标出来）。
        note: 补充说明，如「隐私检查没有完成，请自己看一下」。
    """

    question: str
    content: str
    items: tuple[SensitiveItem, ...] = ()
    note: str = ""


class ApprovalOutcome(StrEnum):
    """确认的结果。"""

    ALLOWED = "allowed"
    DENIED = "denied"
    EXPIRED = "expired"
    """超时没有回应，按不允许处理。"""


@dataclass(frozen=True)
class PendingApproval:
    """一条还在等用户回应的确认。"""

    call_id: str
    tool: str
    request: ApprovalRequest
    timeout_s: float


class ApprovalGate:
    """一轮里等待用户确认的调用（按 call_id）。

    先 ``open`` 登记（同步，保证 ``approval`` 事件发出去之前就能接受回应），再 ``wait`` 等结果。
    """

    def __init__(self) -> None:
        self._waiting: dict[str, tuple[PendingApproval, asyncio.Future[bool]]] = {}

    def open(self, call_id: str, tool: str, request: ApprovalRequest, timeout_s: float) -> None:
        """登记一条待确认的调用。"""
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._waiting[call_id] = (PendingApproval(call_id, tool, request, timeout_s), future)

    async def wait(self, call_id: str) -> ApprovalOutcome:
        """等用户回应，最多登记时给的秒数；超时按不允许处理。"""
        approval, future = self._waiting[call_id]
        try:
            allowed = await asyncio.wait_for(future, approval.timeout_s)
        except TimeoutError:
            return ApprovalOutcome.EXPIRED
        finally:
            self._waiting.pop(call_id, None)
        return ApprovalOutcome.ALLOWED if allowed else ApprovalOutcome.DENIED

    def resolve(self, call_id: str, allow: bool) -> bool:
        """用户点了按钮；这条确认不存在（已处理、已超时）时返回 False。"""
        entry = self._waiting.get(call_id)
        if entry is None or entry[1].done():
            return False
        entry[1].set_result(allow)
        return True

    def pending(self) -> list[PendingApproval]:
        """还在等待的确认（刷新页面后重新显示卡片用）。"""
        return [approval for approval, future in self._waiting.values() if not future.done()]
