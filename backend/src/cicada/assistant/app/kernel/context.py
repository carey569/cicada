"""一轮对话运行期间的状态（``TurnContext``）和循环的参数（``LoopSettings``）。"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from ...domain.model import (
    CitationRef,
    Conversation,
    LogMessage,
    MessageId,
    ReminderRef,
    StopReason,
    Turn,
    TurnId,
)
from .approvals import ApprovalGate
from .citations import RecordResolver


@dataclass(frozen=True)
class LoopSettings:
    """循环的参数（组合根从 ``CICADA_AGENT_*`` 配置读出后传入）。"""

    max_steps: int = 20
    """一轮最多几次允许调用工具的请求；超出后再发一次 ``tool_choice=none`` 的收尾请求。"""
    max_output_tokens: int = 8192
    tool_timeout_s: float = 15.0
    tool_result_max_chars: int = 8000
    turn_token_budget: int = 400_000
    """本轮累计 token 上限（防失控）。"""
    failure_hint_after: int = 3
    """同一轮同一工具第几次失败时加提示。"""
    approval_timeout_s: float = 300.0
    """等用户确认最多多久，超时按不允许处理。"""


@dataclass
class TurnContext:
    """一轮对话的运行状态。

    Attributes:
        conversation: 会话（绑定的模型）。
        turn: 轮次（步数、用量）。
        history: 之前已完成轮次的消息（从截断起点开始），整轮不变。
        messages: 本轮已经写入日志的消息（第一条是用户消息）。
        user_text: 用户原话（不含注入块）。
        timezone: 用户时区。
        started_at: 本轮开始的时间（UTC）。
        resolver: 引用补全。
        truncated_from: 本轮开始时历史截断前的起点（写事件用）。
        approvals: 请用户确认的通道；None 时需要确认的调用一律拒绝。
    """

    conversation: Conversation
    turn: Turn
    history: list[LogMessage]
    messages: list[LogMessage]
    user_text: str
    timezone: str
    started_at: datetime
    resolver: RecordResolver
    truncated_from: TurnId | None = None
    truncated: bool = False
    approvals: ApprovalGate | None = None
    citations: list[CitationRef] = field(default_factory=list)
    reminders: list[ReminderRef] = field(default_factory=list)
    invalid_citations: int = 0
    tool_failures: Counter[str] = field(default_factory=Counter)
    tools_called: Counter[str] = field(default_factory=Counter)
    answer_parts: list[str] = field(default_factory=list)
    last_assistant_id: MessageId | None = None
    stop_reason: StopReason | None = None

    @property
    def turn_id(self) -> TurnId:
        """轮次 ID。"""
        if self.turn.id is None:  # pragma: no cover  StartTurn 之后一定有 ID
            raise RuntimeError("轮次还没有 ID")
        return self.turn.id

    @property
    def conversation_id(self) -> int:
        """会话 ID。"""
        return self.turn.conversation_id

    @property
    def answer(self) -> str:
        """本轮所有助手消息正文按顺序拼接。"""
        return "".join(self.answer_parts)

    def remember_reminder(self, ref: ReminderRef) -> None:
        """记下本轮改过的提醒（同一提醒只留最后一次）。"""
        self.reminders = [r for r in self.reminders if r.reminder_id != ref.reminder_id]
        self.reminders.append(ref)
