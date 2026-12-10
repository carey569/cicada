"""循环和 ``RunTurn`` 对外产出的事件。不知道 SSE 的存在：编码在 ``adapters/api/sse.py``。"""

from dataclasses import dataclass

from ...domain.model import CitationRef, ConversationId, MessageId, ReminderRef, TurnId, Usage
from .approvals import ApprovalOutcome, ApprovalRequest


@dataclass(frozen=True)
class TurnStarted:
    """本轮开始（SSE ``turn``）。"""

    conversation_id: ConversationId
    turn_id: TurnId


@dataclass(frozen=True)
class Thinking:
    """模型开始思考（每一步最多一次）。"""


@dataclass(frozen=True)
class TextChunk:
    """回答的文字增量。"""

    delta: str


@dataclass(frozen=True)
class ToolStarted:
    """开始执行一个工具调用。"""

    call_id: str
    name: str
    label: str


@dataclass(frozen=True)
class ToolFinished:
    """一个工具调用执行完。"""

    call_id: str
    name: str
    ok: bool


@dataclass(frozen=True)
class ApprovalRequested:
    """一个工具调用要先请用户确认（循环在等回应）。"""

    call_id: str
    name: str
    request: ApprovalRequest
    timeout_s: float


@dataclass(frozen=True)
class ApprovalResolved:
    """用户回应了确认，或者超时。"""

    call_id: str
    outcome: ApprovalOutcome


@dataclass(frozen=True)
class CitationFound:
    """回答里引用了一条记录（同一轮同一记录只发一次）。"""

    ref: CitationRef


@dataclass(frozen=True)
class ReminderChanged:
    """本轮创建或修改了提醒。"""

    ref: ReminderRef


@dataclass(frozen=True)
class TurnDone:
    """本轮正常结束（最后一条事件）。"""

    message_id: MessageId | None
    usage: Usage


@dataclass(frozen=True)
class TurnFailed:
    """本轮失败或被停止（最后一条事件）。"""

    code: str
    message: str


type AgentEvent = (
    TurnStarted
    | Thinking
    | TextChunk
    | ToolStarted
    | ToolFinished
    | ApprovalRequested
    | ApprovalResolved
    | CitationFound
    | ReminderChanged
    | TurnDone
    | TurnFailed
)

TERMINAL_EVENTS = (TurnDone, TurnFailed)
"""收到它们之后流就结束了。"""
