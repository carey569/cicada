"""assistant 领域模型：会话、轮次、会话日志条目（详细设计 §2）。

轮次状态::

    running ──正常结束──► completed
       ├──出错 / 超时 / 进程中断──► failed
       └──用户点「停止」──► cancelled

只有 ``completed`` 的轮次进入后续请求的上下文；``failed`` 和 ``cancelled`` 整轮排除（§3.3）。
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

from .errors import InvalidMessageError, TurnNotRunningError

type ConversationId = int
type TurnId = int
type MessageId = int

MAX_MESSAGE_CHARS = 8000
"""用户一条消息最多多少字。"""
DRAFT_TITLE_CHARS = 20
"""草稿标题取用户原话的前多少个字。"""
TITLE_MAX_CHARS = 30
"""自动生成的标题最多保留多少个字（提示词要求不超过 12 个字，这里只做兜底）。"""


class TurnStatus(StrEnum):
    """轮次状态。"""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StopReason(StrEnum):
    """一轮为什么结束。"""

    FINAL = "final"
    """模型给出了不带工具调用的回答。"""
    MAX_STEPS = "max_steps"
    """超过步数，用收尾请求结束。"""
    LENGTH = "length"
    """回答被输出上限截断。"""
    EMPTY = "empty"
    """模型既没回答也没调用工具。"""
    MODEL_ERROR = "model_error"
    INTERNAL_ERROR = "internal_error"
    INTERRUPTED = "interrupted"
    """进程退出或心跳超时。"""
    CANCELLED = "cancelled"
    """用户点了「停止」。"""


class TitleSource(StrEnum):
    """会话标题从哪来。"""

    NONE = "none"
    DRAFT = "draft"
    AUTO = "auto"
    USER = "user"


class Role(StrEnum):
    """会话日志里一条消息的角色。"""

    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(frozen=True)
class ModelBinding:
    """会话创建时绑定的模型：provider、模型名、思考参数，之后不变。"""

    provider: str
    model: str
    thinking: bool = False
    effort: str | None = None

    def params(self) -> dict[str, object]:
        """写进 ``conversations.model_params`` 的内容。"""
        data: dict[str, object] = {"thinking": self.thinking}
        if self.effort is not None:
            data["effort"] = self.effort
        return data


@dataclass(frozen=True)
class Usage:
    """token 用量（缺失的数按 0 计）。"""

    input_tokens: int = 0
    cache_hit_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        """累加。"""
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            cache_hit_tokens=self.cache_hit_tokens + other.cache_hit_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
        )

    @property
    def total(self) -> int:
        """输入 + 输出。"""
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class ToolCall:
    """助手消息里的一项工具调用；``arguments`` 是模型给的原始 JSON 字符串，原样保存、原样回传。"""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class CitationRef:
    """本轮发出的一条引用（SSE ``citation`` 事件和 ``turns.citations`` 快照）。"""

    record_id: str
    kind: str
    title: str
    snippet: str
    created_at: datetime


@dataclass(frozen=True)
class ReminderRef:
    """本轮创建或修改的提醒（SSE ``reminder`` 事件和 ``turns.reminder_refs`` 快照）。"""

    reminder_id: str
    title: str
    next_fire_at: datetime | None
    rrule: str | None


@dataclass(frozen=True)
class LogMessage:
    """会话日志的一条：发给模型、或模型返回的消息，只追加。

    Attributes:
        step: 0 是用户消息；1..21 是第几次模型请求，工具结果与产生它的助手消息同一 step。
        text: 正文（中性格式里的文本部件）；只调用工具的助手消息为空字符串。
        reasoning_content: 仅 assistant，原样回传。
        tool_calls: 仅 assistant。
        tool_call_id: 仅 tool。
        usage: 仅 assistant：这一步的用量。
        meta: 不发给模型的辅助信息（用户原话、注入时间、工具名和耗时等）。
    """

    conversation_id: ConversationId
    turn_id: TurnId
    step: int
    role: Role
    text: str
    reasoning_content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    usage: Usage | None = None
    meta: Mapping[str, object] = field(default_factory=dict)
    id: MessageId | None = None
    created_at: datetime | None = None

    def chars(self) -> int:
        """估算 token 用的字符数：正文 + 思考 + 工具参数。"""
        return (
            len(self.text)
            + len(self.reasoning_content or "")
            + sum(len(c.name) + len(c.arguments) for c in self.tool_calls)
        )

    def with_id(self, message_id: MessageId, created_at: datetime | None = None) -> "LogMessage":
        """写入后带上 ID。"""
        return replace(self, id=message_id, created_at=created_at)


def validate_message_text(text: str) -> str:
    """用户消息：去掉首尾空白后不能为空，不能超过 8000 字。

    Raises:
        InvalidMessageError: 为空或过长。
    """
    stripped = text.strip()
    if not stripped:
        raise InvalidMessageError("消息不能为空")
    if len(stripped) > MAX_MESSAGE_CHARS:
        raise InvalidMessageError(f"消息不能超过 {MAX_MESSAGE_CHARS} 字")
    return stripped


@dataclass
class Conversation:
    """会话：绑定的模型、标题、历史截断起点。"""

    binding: ModelBinding
    id: ConversationId | None = None
    title: str | None = None
    title_source: TitleSource = TitleSource.NONE
    context_start_turn_id: TurnId | None = None
    last_turn_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    deleted_at: datetime | None = None

    @classmethod
    def new(cls, binding: ModelBinding, now: datetime) -> "Conversation":
        """新建会话。"""
        return cls(binding=binding, created_at=now, updated_at=now)

    @property
    def is_deleted(self) -> bool:
        """是否已删除。"""
        return self.deleted_at is not None

    def start_turn(self, user_text: str, now: datetime) -> None:
        """开始一轮：还没有标题时先用用户原话前 20 个字作草稿标题。"""
        if self.title_source is TitleSource.NONE:
            self.title = " ".join(user_text.split())[:DRAFT_TITLE_CHARS]
            self.title_source = TitleSource.DRAFT
        self.last_turn_at = now
        self.updated_at = now

    @property
    def wants_auto_title(self) -> bool:
        """还没有自动标题、也没被用户改过。"""
        return self.title_source in (TitleSource.NONE, TitleSource.DRAFT)

    def apply_auto_title(self, title: str, now: datetime) -> bool:
        """写入自动生成的标题；用户改过的标题不覆盖。返回是否写入。"""
        title = " ".join(title.split())[:TITLE_MAX_CHARS]
        if not title or not self.wants_auto_title:
            return False
        self.title = title
        self.title_source = TitleSource.AUTO
        self.updated_at = now
        return True

    def rename(self, title: str, now: datetime) -> None:
        """用户手动改标题（之后不再自动覆盖）。"""
        self.title = " ".join(title.split())[:TITLE_MAX_CHARS] or None
        self.title_source = TitleSource.USER
        self.updated_at = now

    def move_context_start(self, turn_id: TurnId, now: datetime) -> TurnId | None:
        """把历史截断起点前移到 ``turn_id``，返回原来的起点。"""
        previous = self.context_start_turn_id
        self.context_start_turn_id = turn_id
        self.updated_at = now
        return previous


@dataclass
class Turn:
    """一轮对话：用户发一条消息到 agent 给出最终回答的全过程。"""

    conversation_id: ConversationId
    system_prompt: str
    tools_digest: str
    started_at: datetime
    heartbeat_at: datetime
    id: TurnId | None = None
    status: TurnStatus = TurnStatus.RUNNING
    steps: int = 0
    stop_reason: StopReason | None = None
    idempotency_key: str | None = None
    usage: Usage = field(default_factory=Usage)
    last_input_tokens: int = 0
    """最后一次请求的实际输入 token 数（下一轮判断是否截断历史用）。"""
    citations: tuple[CitationRef, ...] = ()
    reminder_refs: tuple[ReminderRef, ...] = ()
    error_code: str | None = None
    error_message: str | None = None
    finished_at: datetime | None = None

    @classmethod
    def start(
        cls,
        conversation_id: ConversationId,
        *,
        system_prompt: str,
        tools_digest: str,
        idempotency_key: str | None,
        now: datetime,
    ) -> "Turn":
        """新的一轮（running）。"""
        return cls(
            conversation_id=conversation_id,
            system_prompt=system_prompt,
            tools_digest=tools_digest,
            idempotency_key=idempotency_key,
            started_at=now,
            heartbeat_at=now,
        )

    @property
    def is_running(self) -> bool:
        """是否还在进行。"""
        return self.status is TurnStatus.RUNNING

    def advance(self) -> int:
        """进入下一步，返回步号（从 1 开始）。

        Raises:
            TurnNotRunningError: 轮次已经结束。
        """
        self._require_running()
        self.steps += 1
        return self.steps

    def record_step(self, usage: Usage) -> None:
        """累加一步的用量，记下这一步的输入 token 数。"""
        self.usage = self.usage + usage
        self.last_input_tokens = usage.input_tokens

    def complete(
        self,
        reason: StopReason,
        now: datetime,
        *,
        citations: tuple[CitationRef, ...] = (),
        reminder_refs: tuple[ReminderRef, ...] = (),
    ) -> None:
        """正常结束。

        Raises:
            TurnNotRunningError: 轮次已经结束。
        """
        self._require_running()
        self.status = TurnStatus.COMPLETED
        self.stop_reason = reason
        self.citations = citations
        self.reminder_refs = reminder_refs
        self.finished_at = now

    def fail(self, reason: StopReason, code: str, message: str, now: datetime) -> None:
        """失败结束。

        Raises:
            TurnNotRunningError: 轮次已经结束。
        """
        self._require_running()
        self.status = TurnStatus.FAILED
        self.stop_reason = reason
        self.error_code = code
        self.error_message = message
        self.finished_at = now

    def cancel(self, now: datetime) -> bool:
        """用户停止；已经结束的轮次不变。返回是否真的停止了。"""
        if not self.is_running:
            return False
        self.status = TurnStatus.CANCELLED
        self.stop_reason = StopReason.CANCELLED
        self.error_code = "TURN_CANCELLED"
        self.error_message = "已停止生成"
        self.finished_at = now
        return True

    def is_stale(self, now: datetime, timeout: timedelta) -> bool:
        """进行中、但心跳已经超时（进程崩溃留下的半截轮次）。"""
        return self.is_running and now - self.heartbeat_at > timeout

    def _require_running(self) -> None:
        if not self.is_running:
            raise TurnNotRunningError(self.id)
