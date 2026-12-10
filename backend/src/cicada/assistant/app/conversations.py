"""会话的用例：新建、列表、详情、分页取历史轮次（详细设计 §9.1）。

轮次的展示投影（``TurnView``）只用日志里的内容：用户原话取 user 消息的 ``meta.userText``（不含注入块），
回答是本轮所有助手消息正文按顺序拼接；失败轮次的回答为空（流中断的那一步没有入日志）；思考内容不返回。
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from ..domain.model import (
    CitationRef,
    Conversation,
    ConversationId,
    LogMessage,
    ReminderRef,
    Role,
    Turn,
    TurnId,
    TurnStatus,
)
from .kernel.approvals import PendingApproval
from .ports import Clock, ConversationSummary, ModelCatalog, UnitOfWorkFactory

RECENT_TURNS = 30
"""会话详情里带最近多少轮。"""
PREVIEW_CHARS = 60


@dataclass(frozen=True)
class ToolUse:
    """一次工具调用（给人看的）。"""

    name: str
    label: str
    ok: bool


@dataclass(frozen=True)
class TurnView:
    """一轮的展示内容。"""

    id: TurnId
    status: TurnStatus
    user_text: str
    answer: str
    tools: tuple[ToolUse, ...]
    citations: tuple[CitationRef, ...]
    reminders: tuple[ReminderRef, ...]
    error_code: str | None
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None
    pending_approvals: tuple[PendingApproval, ...] = ()
    """还在等用户确认的工具调用（只有正在运行的轮次可能有；刷新页面后重新显示确认卡片）。"""


@dataclass(frozen=True)
class ConversationDetail:
    """会话详情：最近 30 轮（按时间从旧到新）。"""

    conversation: Conversation
    turns: tuple[TurnView, ...]
    has_more_turns: bool


@dataclass(frozen=True)
class ConversationPage:
    """会话列表的一页。"""

    items: tuple[ConversationSummary, ...]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True)
class TurnPage:
    """历史轮次的一页：第 1 页是最新的若干轮，页内按时间从旧到新。"""

    items: tuple[TurnView, ...]
    total: int
    page: int
    page_size: int


def turn_view(turn: Turn, messages: Sequence[LogMessage]) -> TurnView:
    """一轮的展示投影。"""
    if turn.id is None:  # pragma: no cover
        raise ValueError("轮次还没有 ID")
    user_text = ""
    answer: list[str] = []
    tools: list[ToolUse] = []
    for message in messages:
        if message.role is Role.USER:
            raw = message.meta.get("userText")
            user_text = raw if isinstance(raw, str) else message.text
        elif message.role is Role.ASSISTANT:
            answer.append(message.text)
        elif message.role is Role.TOOL and not message.meta.get("skipped"):
            label = message.meta.get("label")
            tools.append(
                ToolUse(
                    name=str(message.meta.get("tool") or ""),
                    label=label if isinstance(label, str) else "",
                    ok=bool(message.meta.get("ok")),
                )
            )
    return TurnView(
        id=turn.id,
        status=turn.status,
        user_text=user_text,
        answer="" if turn.status is TurnStatus.FAILED else "".join(answer),
        tools=tuple(tools),
        citations=turn.citations,
        reminders=turn.reminder_refs,
        error_code=turn.error_code if turn.status is not TurnStatus.COMPLETED else None,
        error_message=turn.error_message if turn.status is not TurnStatus.COMPLETED else None,
        started_at=turn.started_at,
        finished_at=turn.finished_at,
    )


def preview_of(text: str | None) -> str | None:
    """列表里的预览：一行，最多 60 字。"""
    if not text:
        return None
    flat = " ".join(text.split())
    return flat if len(flat) <= PREVIEW_CHARS else flat[:PREVIEW_CHARS] + "……"


class CreateConversation:
    """新建会话：绑定当前 ``agent`` 角色的 provider、模型和思考参数。"""

    def __init__(self, uow: UnitOfWorkFactory, catalog: ModelCatalog, clock: Clock) -> None:
        self._uow = uow
        self._catalog = catalog
        self._clock = clock

    async def __call__(self) -> Conversation:
        """执行。"""
        conversation = Conversation.new(self._catalog.current_binding(), self._clock.now())
        async with self._uow() as uow:
            added = await uow.conversations.add(conversation)
            await uow.commit()
        return added


class ListConversations:
    """会话列表：按 ``last_turn_at`` 倒序（还没有轮次的排最后），同时间按 ID 倒序。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, page: int, page_size: int) -> ConversationPage:
        """执行。"""
        async with self._uow() as uow:
            items, total = await uow.conversations.page((page - 1) * page_size, page_size)
        return ConversationPage(items=tuple(items), total=total, page=page, page_size=page_size)


async def _views(uow_factory: UnitOfWorkFactory, turns: Sequence[Turn]) -> tuple[TurnView, ...]:
    ids = [t.id for t in turns if t.id is not None]
    async with uow_factory() as uow:
        messages = await uow.messages.for_turns(ids)
    by_turn: dict[TurnId, list[LogMessage]] = {}
    for message in messages:
        by_turn.setdefault(message.turn_id, []).append(message)
    return tuple(turn_view(t, by_turn.get(t.id or 0, [])) for t in turns)


class PendingApprovals(Protocol):
    """本进程里正在等用户确认的工具调用（由 ``TurnSupervisor`` 实现）。"""

    def pending_approvals(self, turn_id: TurnId) -> list[PendingApproval]:
        """这一轮还在等待的确认。"""
        ...


class GetConversation:
    """会话详情：含最近 30 轮（更早的用 ``ListTurns`` 分页取）；运行中的轮次带上还在等待的确认。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        recent_turns: int = RECENT_TURNS,
        approvals: PendingApprovals | None = None,
    ) -> None:
        self._uow = uow
        self._recent = recent_turns
        self._approvals = approvals

    async def __call__(self, conversation_id: ConversationId) -> ConversationDetail:
        """执行。

        Raises:
            ConversationNotFoundError: 会话不存在或已删除。
        """
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id)
            turns, total = await uow.turns.page(conversation_id, 0, self._recent)
        views = await _views(self._uow, turns)
        if self._approvals is not None:
            views = tuple(self._with_approvals(v) for v in views)
        return ConversationDetail(
            conversation=conversation, turns=views, has_more_turns=total > len(turns)
        )

    def _with_approvals(self, view: TurnView) -> TurnView:
        if view.status is not TurnStatus.RUNNING or self._approvals is None:
            return view
        pending = self._approvals.pending_approvals(view.id)
        return replace(view, pending_approvals=tuple(pending)) if pending else view


class ListTurns:
    """历史轮次分页：第 1 页是最新的 ``page_size`` 轮，第 2 页是再往前的；页内按时间从旧到新。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(
        self, conversation_id: ConversationId, page: int, page_size: int
    ) -> TurnPage:
        """执行。

        Raises:
            ConversationNotFoundError: 会话不存在或已删除。
        """
        async with self._uow() as uow:
            await uow.conversations.get(conversation_id)
            turns, total = await uow.turns.page(conversation_id, (page - 1) * page_size, page_size)
        return TurnPage(
            items=await _views(self._uow, turns), total=total, page=page, page_size=page_size
        )
