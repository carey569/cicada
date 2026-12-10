"""钩子（详细设计 §4.3）：五个挂点 ``before_step``、``before_request``、``before_tool``、
``after_tool``、``turn_end``。

- ``before_request`` 只读：想让模型多看到东西，只能通过提示片段或上下文提供者（一定会被记进日志）。
- ``before_tool`` 返回 allow / deny / ask；第一个非 allow 的生效。``ask`` 时循环请用户确认
  （``kernel/approvals.py``），一轮没有确认通道（``TurnContext.approvals`` 为 None）时按 deny 处理。
- ``turn_end`` 在成功、失败、停止时都调用；钩子自己出错只记日志，不影响本轮结果。
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal

from ...domain.model import MessageId, StopReason, TurnStatus, Usage
from ..ports import ModelRequest
from .approvals import ApprovalRequest
from .tools import ToolResult, ToolSpec

if TYPE_CHECKING:
    from .context import TurnContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolDecision:
    """``before_tool`` 的决定。"""

    action: Literal["allow", "deny", "ask"]
    reason: str = ""
    """deny：拒绝的原因；ask：用户不允许时给模型的提示（如「可以去掉个人信息后再搜」）。"""
    request: ApprovalRequest | None = None
    """ask：要用户确认的内容。"""

    @classmethod
    def allow(cls) -> "ToolDecision":
        """放行。"""
        return cls("allow")

    @classmethod
    def deny(cls, reason: str) -> "ToolDecision":
        """拒绝；原因作为工具错误结果交给模型。"""
        return cls("deny", reason)

    @classmethod
    def ask(cls, reason: str, request: ApprovalRequest | None = None) -> "ToolDecision":
        """先请用户确认；``reason`` 是用户不允许时给模型的提示。"""
        return cls("ask", reason, request)


@dataclass(frozen=True)
class PreparedCall:
    """解析过参数的一次工具调用。

    Attributes:
        call_id: 模型给的调用 ID。
        name: 工具名。
        arguments: 原始参数字符串。
        spec: 对应的工具；未知工具为 None。
        args: 解析后的参数；解析失败为 None。
        error: 解析失败时的错误结果（未知工具、参数错误）。
        label: 给人看的进度说明。
    """

    call_id: str
    name: str
    arguments: str
    spec: ToolSpec | None
    args: object | None
    error: ToolResult | None
    label: str

    @property
    def ok(self) -> bool:
        """参数解析成功、可以执行。"""
        return self.error is None and self.spec is not None


@dataclass(frozen=True)
class TurnOutcome:
    """一轮的结果（``turn_end`` 用）。"""

    status: TurnStatus
    stop_reason: StopReason | None
    usage: Usage
    message_id: MessageId | None = None
    error_code: str | None = None
    error_message: str | None = None


class AgentHook:
    """钩子基类：默认全是空实现，子类只覆盖需要的方法。``order`` 小的先执行。"""

    name: ClassVar[str] = "hook"
    order: ClassVar[int] = 100

    async def before_step(self, turn: "TurnContext", step: int) -> None:
        """每一步发请求之前。"""

    async def before_request(self, turn: "TurnContext", request: ModelRequest) -> None:
        """请求组装好之后（只读）。"""

    async def before_tool(self, turn: "TurnContext", call: PreparedCall) -> ToolDecision:
        """执行工具之前。"""
        return ToolDecision.allow()

    async def after_tool(
        self, turn: "TurnContext", call: PreparedCall, result: ToolResult
    ) -> ToolResult:
        """工具执行完（可以替换结果）。"""
        return result

    async def turn_end(self, turn: "TurnContext", outcome: TurnOutcome) -> None:
        """本轮结束（成功、失败、停止都会调用）。"""


class HookChain:
    """按 ``order`` 依次调用钩子。"""

    def __init__(self, hooks: Sequence[AgentHook]) -> None:
        self._hooks = sorted(hooks, key=lambda h: (h.order, h.name))

    async def before_step(self, turn: "TurnContext", step: int) -> None:
        """依次调用 ``before_step``。"""
        for hook in self._hooks:
            await hook.before_step(turn, step)

    async def before_request(self, turn: "TurnContext", request: ModelRequest) -> None:
        """依次调用 ``before_request``。"""
        for hook in self._hooks:
            await hook.before_request(turn, request)

    async def before_tool(self, turn: "TurnContext", call: PreparedCall) -> ToolDecision:
        """第一个非 allow 的决定生效。"""
        for hook in self._hooks:
            decision = await hook.before_tool(turn, call)
            if decision.action != "allow":
                return decision
        return ToolDecision.allow()

    async def after_tool(
        self, turn: "TurnContext", call: PreparedCall, result: ToolResult
    ) -> ToolResult:
        """依次调用 ``after_tool``，前一个的输出是后一个的输入。"""
        for hook in self._hooks:
            result = await hook.after_tool(turn, call, result)
        return result

    async def turn_end(self, turn: "TurnContext", outcome: TurnOutcome) -> None:
        """依次调用 ``turn_end``；单个钩子出错只记日志。"""
        for hook in self._hooks:
            try:
                await hook.turn_end(turn, outcome)
            except Exception:
                logger.exception("钩子 %s 的 turn_end 出错", hook.name)
