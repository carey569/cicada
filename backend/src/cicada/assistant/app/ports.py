"""assistant 的端口：模型、仓储、事务、时钟、用户设置、事件日志，以及跨领域的 RecordSearch、
RecordWriter、ReminderBook（共用约定第 5 节）。

这里的数据类型（``RecordHit``、``ReminderView`` 等）由本领域自己定义；适配器把 records / reminders
用例的结果转换过来，把它们的异常转换成 ``ToolDomainError`` / ``RecordNotFound``。
"""

from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Literal, Protocol, Self

from ..domain.history import TurnSize
from ..domain.model import (
    Conversation,
    ConversationId,
    LogMessage,
    ModelBinding,
    ToolCall,
    Turn,
    TurnId,
    Usage,
)
from ..domain.privacy import SensitiveItem

# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------

type ToolChoice = Literal["auto", "none"]
type FinishReason = Literal["stop", "tool_calls", "length"]


@dataclass(frozen=True)
class ToolDefinition:
    """发给模型的工具定义（``parameters`` 是 JSON Schema，由 ``ToolCodec`` 从参数 dataclass 生成）。"""

    name: str
    description: str
    parameters: Mapping[str, object]


@dataclass(frozen=True)
class Trace:
    """模型层写 ``llm_calls`` 用的上下文。"""

    conversation_id: ConversationId
    turn_id: TurnId
    step: int


@dataclass(frozen=True)
class ModelRequest:
    """一次模型请求：只用 ``turns`` + ``messages`` 两张表就能原样重建（§3.2）。"""

    binding: ModelBinding
    system: str
    messages: Sequence[LogMessage]
    tools: Sequence[ToolDefinition]
    tool_choice: ToolChoice
    max_output_tokens: int
    trace: Trace


@dataclass(frozen=True)
class ModelOutput:
    """一次模型请求的完整结果。"""

    text: str
    reasoning: str | None
    tool_calls: tuple[ToolCall, ...]
    finish_reason: FinishReason
    usage: Usage


@dataclass(frozen=True)
class ReasoningDelta:
    """思考内容的增量。"""

    text: str


@dataclass(frozen=True)
class TextDelta:
    """回答正文的增量。"""

    text: str


@dataclass(frozen=True)
class Finished:
    """最后一个事件：完整结果（工具调用已由适配器组装好）。"""

    output: ModelOutput


type ModelEvent = ReasoningDelta | TextDelta | Finished


class ChatModel(Protocol):
    """``agent`` 角色的流式对话。"""

    def stream(self, request: ModelRequest) -> AsyncGenerator[ModelEvent]:
        """流式调用，最后一个事件是 ``Finished``。

        Raises:
            ModelUnavailableError: 模型不可用（已下线、多次重试仍失败）。
            ModelRequestError: 模型拒绝了请求（400 一类）。
        """
        ...


class ModelCatalog(Protocol):
    """当前配置的 ``agent`` 模型，以及会话绑定的模型是否仍然可用。"""

    def current_binding(self) -> ModelBinding:
        """新建会话时绑定的 provider、模型和思考参数。"""
        ...

    def is_available(self, binding: ModelBinding) -> bool:
        """绑定的模型是否仍然可用（模型层的配置和健康检查结果）。"""
        ...


class TitleGenerator(Protocol):
    """用 ``fast`` 角色概括会话标题。"""

    async def generate(self, conversation_id: ConversationId, user_text: str, answer: str) -> str:
        """返回标题（不超过 12 个字）；失败抛异常。"""
        ...


# ---------------------------------------------------------------------------
# 跨领域：records
# ---------------------------------------------------------------------------


class RecordNotFound(LookupError):  # noqa: N818  端口契约里的名字（共用约定第 5 节）
    """记录不存在或已删除。"""

    def __init__(self, record_id: str) -> None:
        super().__init__(f"记录 {record_id} 不存在")
        self.record_id = record_id


@dataclass(frozen=True)
class RecordReminder:
    """由某条记录创建的提醒（加工时自动创建，或用户采纳建议创建）；时间都是 UTC。"""

    reminder_id: str
    title: str
    status: str | None
    """``active``、``fired``、``missed``、``done``、``cancelled``；查不到当前状态时为 None。"""
    fire_at: datetime
    """第一次提醒的时间。"""
    next_fire_at: datetime | None
    """下一次要提醒的时间；只有 ``active`` 时有值。"""
    rrule: str | None
    auto: bool
    """True：记录加工时自动创建；False：用户采纳建议创建。"""


@dataclass(frozen=True)
class RecordHit:
    """一条检索结果。"""

    record_id: str
    kind: str
    title: str | None
    snippet: str
    created_at: datetime
    score: float
    reminders: tuple[RecordReminder, ...] = ()
    """由这条记录创建的提醒。"""


@dataclass(frozen=True)
class RecordContent:
    """一条记录的正文片段（从 ``offset`` 开始）。"""

    record_id: str
    kind: str
    title: str | None
    text: str
    offset: int
    next_offset: int | None
    total_chars: int
    created_at: datetime
    source_url: str | None
    reminders: tuple[RecordReminder, ...] = ()
    """由这条记录创建的提醒。"""
    note: str = ""
    """附言和用户后来补充的内容。"""


@dataclass(frozen=True)
class RecordRef:
    """新保存的记录。"""

    record_id: str
    kind: str
    title: str | None


class RecordSearch(Protocol):
    """检索和读取用户的记录。"""

    async def search(
        self,
        query: str,
        kinds: Sequence[str] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 8,
    ) -> list[RecordHit]:
        """混合检索（只返回加工完成、未删除的记录）。"""
        ...

    async def get(self, record_id: str, offset: int = 0, max_chars: int = 6000) -> RecordContent:
        """读一条记录的正文片段。

        Raises:
            RecordNotFound: 记录不存在或已删除。
        """
        ...


class RecordWriter(Protocol):
    """在对话里保存或修改已有记录。"""

    async def save_text(self, text: str, tags: Sequence[str] | None = None) -> RecordRef:
        """保存为一条文字记录（入队加工）。"""
        ...

    async def update(
        self,
        record_id: str,
        *,
        append_note: str | None = None,
        title: str | None = None,
        tags: Sequence[str] | None = None,
    ) -> RecordRef:
        """追加补充内容（不改原文），改标题或完整标签列表；没有给的不改。"""
        ...


# ---------------------------------------------------------------------------
# 跨领域：reminders
# ---------------------------------------------------------------------------

type ReminderStatusFilter = Literal["open", "done", "cancelled", "all"]


@dataclass(frozen=True)
class ReminderView:
    """一条提醒（时间都是 UTC）。"""

    reminder_id: str
    title: str
    note: str | None
    status: str
    fire_at: datetime
    next_fire_at: datetime | None
    rrule: str | None
    advance: tuple[str, ...] = ()
    """提前提醒（ISO 8601 时长，如 ``P30D``），从早到晚。"""
    next_notice_at: datetime | None = None
    notices: tuple[tuple[str, datetime], ...] = ()
    """当前这一次的每个提前提醒：``(提前量, 时间)``，和 ``advance`` 一一对应；不在等待中时为空。"""


class Keep(Enum):
    """``ReminderChanges`` 里「这个字段不改」的标记（与显式传 None 区分）。"""

    KEEP = "KEEP"


KEEP = Keep.KEEP


@dataclass(frozen=True)
class ReminderChanges:
    """修改提醒：没给的字段保持 ``KEEP``；``rrule`` / ``note`` 为 None 表示清空，``advance`` 为空元组表示去掉。"""

    title: str | Keep = KEEP
    fire_at: datetime | Keep = KEEP
    rrule: str | Keep | None = KEEP
    note: str | Keep | None = KEEP
    advance: tuple[str, ...] | Keep = KEEP


class ReminderBook(Protocol):
    """创建、查询、修改、取消提醒（``source = 'chat'``）。

    失败时抛 ``ToolDomainError``（错误码如 ``REMINDER_IN_PAST``、``REMINDER_INVALID_RRULE``、
    ``REMINDER_NOT_FOUND``），原样作为工具错误结果交给模型改正。
    """

    async def create(
        self,
        title: str,
        fire_at: datetime,
        rrule: str | None,
        note: str | None,
        source_message_id: str,
        advance: tuple[str, ...] = (),
    ) -> ReminderView:
        """新建提醒；``advance`` 是提前提醒（ISO 8601 时长）。"""
        ...

    async def list(
        self,
        status: ReminderStatusFilter,
        start: datetime | None,
        end: datetime | None,
        limit: int,
    ) -> list[ReminderView]:
        """按状态和触发时间范围列出提醒。``open`` 表示还没完成的（含已经响过的）。"""
        ...

    async def update(self, reminder_id: str, changes: ReminderChanges) -> ReminderView:
        """修改提醒。"""
        ...

    async def cancel(self, reminder_id: str) -> ReminderView:
        """取消提醒。"""
        ...


# ---------------------------------------------------------------------------
# 平台：时钟、用户设置、事件日志
# ---------------------------------------------------------------------------


class Clock(Protocol):
    """时钟。"""

    def now(self) -> datetime:
        """带时区的 UTC 时间。"""
        ...


@dataclass(frozen=True)
class WebPage:
    """一条联网搜索结果。

    Attributes:
        title: 网页标题。
        url: 网页地址。
        site: 网站名（没有时为域名）。
        content: 摘要（没有摘要时为片段）。
        published_on: 发布日期；未知为 None。
    """

    title: str
    url: str
    site: str
    content: str
    published_on: date | None


class WebSearchFailed(Exception):  # noqa: N818  端口契约里的名字（与 RecordNotFound 一致）
    """联网搜索失败（服务不可用、密钥无效、余额不足、太频繁）；消息可以直接告诉用户。"""


class WebSearch(Protocol):
    """联网搜索公开网页。"""

    async def search(self, query: str, *, count: int) -> list[WebPage]:
        """搜索。

        Raises:
            WebSearchFailed: 搜索失败。
        """
        ...


class PrivacyCheckFailed(Exception):  # noqa: N818  端口契约里的名字（与 WebSearchFailed 一致）
    """隐私判断没有完成（模型调用失败、输出不合格）。"""


class PrivacyJudge(Protocol):
    """判断一段要发出去的文字里有没有能对应到具体某个人的隐私（快速模型）。"""

    async def find(self, text: str, conversation_id: ConversationId) -> list[SensitiveItem]:
        """返回其中的个人信息；``SensitiveItem.text`` 一定原样出现在 ``text`` 里。

        Raises:
            PrivacyCheckFailed: 判断没有完成。
        """
        ...


class LunarCalendar(Protocol):
    """公历日期对应的农历（问答上下文里写上今天是农历几月几日，模型自己换算常常出错）。"""

    async def describe(self, day: date) -> str | None:
        """如「十一月初二」「闰六月初一」「腊月廿九（除夕）」；超出支持的年份返回 None。"""
        ...


class UserSettings(Protocol):
    """用户设置（``settings`` 表的 ``user.timezone``）。"""

    async def timezone_name(self) -> str:
        """用户时区的 IANA 名称。"""
        ...


class EventLog(Protocol):
    """事件日志（自带事务）。"""

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件。"""
        ...


class BackgroundTasks(Protocol):
    """在后台运行不阻塞本轮的小任务（如生成标题）；进程退出前等它们结束。"""

    def spawn(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        """启动一个后台任务（自己出错只记日志）。"""
        ...


# ---------------------------------------------------------------------------
# 仓储与事务
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConversationSummary:
    """会话列表的一项。"""

    conversation: Conversation
    turn_count: int
    preview: str | None


class ConversationRepository(Protocol):
    """``conversations`` 表。"""

    async def add(self, conversation: Conversation) -> Conversation:
        """插入并返回带 ID 的会话。"""
        ...

    async def get(
        self, conversation_id: ConversationId, *, for_update: bool = False
    ) -> Conversation:
        """按 ID 取；不存在或已删除抛 ``ConversationNotFoundError``。"""
        ...

    async def save(self, conversation: Conversation) -> None:
        """保存修改。"""
        ...

    async def page(self, offset: int, limit: int) -> tuple[list[ConversationSummary], int]:
        """按 ``last_turn_at`` 倒序（没有轮次的排最后，同时间按 ID 倒序）分页，返回 (本页, 总数)。"""
        ...

    async def all(self) -> list[Conversation]:
        """全部未删除的会话（按 ID 排序，导出用）。"""
        ...


class TurnRepository(Protocol):
    """``turns`` 表。"""

    async def add(self, turn: Turn) -> Turn | None:
        """插入；该会话已有进行中的轮次、或幂等键已用过时不插入，返回 None（靠唯一索引保证）。"""
        ...

    async def find_by_idempotency_key(
        self, conversation_id: ConversationId, key: str
    ) -> Turn | None:
        """按幂等键找已有的轮次。"""
        ...

    async def get(self, turn_id: TurnId, *, for_update: bool = False) -> Turn:
        """按 ID 取；不存在抛 ``TurnNotFoundError``。"""
        ...

    async def save(self, turn: Turn) -> None:
        """保存修改。"""
        ...

    async def heartbeat(self, turn_id: TurnId, now: datetime, steps: int | None = None) -> None:
        """更新进行中轮次的心跳（给了 ``steps`` 时也更新步数）；已结束的轮次不变。"""
        ...

    async def reclaim_stale(
        self, cutoff: datetime, now: datetime, conversation_id: ConversationId | None = None
    ) -> list[TurnId]:
        """把心跳早于 ``cutoff`` 的 running 轮次标为 ``failed / interrupted``，返回它们的 ID。"""
        ...

    async def last_completed(self, conversation_id: ConversationId, before: TurnId) -> Turn | None:
        """``before`` 之前最后一个完成的轮次。"""
        ...

    async def completed_sizes(
        self, conversation_id: ConversationId, since: TurnId | None, before: TurnId
    ) -> list[TurnSize]:
        """``[since, before)`` 之间已完成轮次的消息字符数（按 ID 从旧到新）。"""
        ...

    async def page(
        self, conversation_id: ConversationId, offset: int, limit: int
    ) -> tuple[list[Turn], int]:
        """从最新的往前数 ``offset`` 个开始取 ``limit`` 个，本页按 ID 从旧到新返回；附总数。"""
        ...

    async def all_for(self, conversation_id: ConversationId) -> list[Turn]:
        """一个会话的全部轮次（按 ID 排序，导出用）。"""
        ...


class MessageRepository(Protocol):
    """``messages`` 表（只追加）。"""

    async def add(self, message: LogMessage) -> LogMessage:
        """追加一条，返回带 ID 的消息。"""
        ...

    async def context(
        self, conversation_id: ConversationId, start: TurnId | None, before: TurnId
    ) -> list[LogMessage]:
        """``[start, before)`` 之间、已完成轮次的全部消息（按 ID 排序）。"""
        ...

    async def for_turns(self, turn_ids: Sequence[TurnId]) -> list[LogMessage]:
        """这些轮次的全部消息（按 ID 排序）。"""
        ...


class UnitOfWork(Protocol):
    """一次事务。"""

    @property
    def conversations(self) -> ConversationRepository:
        """会话仓储。"""
        ...

    @property
    def turns(self) -> TurnRepository:
        """轮次仓储。"""
        ...

    @property
    def messages(self) -> MessageRepository:
        """会话日志仓储。"""
        ...

    async def __aenter__(self) -> Self:
        """开始事务。"""
        ...

    async def __aexit__(self, *exc_info: object) -> None:
        """未提交的修改全部回滚。"""
        ...

    async def commit(self) -> None:
        """提交。"""
        ...


type UnitOfWorkFactory = Callable[[], UnitOfWork]

SUBJECT_TURN = "turn"
"""事件日志里轮次的 subject_type。"""


# ---------------------------------------------------------------------------
# Phase 1：记忆、画像、准则跨领域端口
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProfileSnapshot:
    """注入系统提示的用户画像快照。"""

    version: int
    content_md: str


class ProfileProvider(Protocol):
    """读取当前用户画像（由 memory 领域提供）。"""

    async def current(self) -> ProfileSnapshot | None:
        """没有非空画像时返回 None。"""
        ...


@dataclass(frozen=True)
class MemorySearchHit:
    """``search_memories`` 工具返回的一条记忆。"""

    memory_id: str
    kind: str
    content: str
    confidence: float
    pinned: bool
    valid_from: date | None


class MemorySearch(Protocol):
    """语义检索用户长期记忆。"""

    async def search(
        self, query: str, *, kinds: Sequence[str] | None = None, limit: int = 8
    ) -> list[MemorySearchHit]:
        """按综合得分返回最相关的记忆。"""
        ...


@dataclass(frozen=True)
class RememberedMemory:
    """``remember`` 工具写入的固定记忆。"""

    memory_id: str
    content: str
    superseded_ids: tuple[str, ...] = ()


class MemoryWriter(Protocol):
    """写入固定记忆。"""

    async def remember(self, content: str, *, kind: str) -> RememberedMemory:
        """创建固定记忆并返回结果。"""
        ...


class GuidelineProvider(Protocol):
    """读取生效中的用户行为准则（由 evolution 领域提供）。"""

    async def active(self, scopes: Sequence[str]) -> list[str]:
        """按生效时间顺序返回准则内容列表。"""
        ...
