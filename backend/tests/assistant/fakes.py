"""assistant 测试用的替身：内存版仓储和 UnitOfWork、脚本化的 ``ChatModel``、内存版的 RecordSearch /
RecordWriter / ReminderBook，以及把它们组装起来跑一轮的 ``Harness``。"""

import asyncio
import copy
import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Self

from cicada.assistant.adapters.llm.codec import DataclassToolCodec
from cicada.assistant.app.core import register_core
from cicada.assistant.app.generate_title import GenerateTitle
from cicada.assistant.app.kernel.components import AgentComponents
from cicada.assistant.app.kernel.context import LoopSettings
from cicada.assistant.app.kernel.events import AgentEvent
from cicada.assistant.app.kernel.hooks import TurnOutcome
from cicada.assistant.app.kernel.loop import AgentLoop
from cicada.assistant.app.kernel.tools import ToolDomainError
from cicada.assistant.app.ports import (
    KEEP,
    ConversationSummary,
    Finished,
    ModelEvent,
    ModelOutput,
    ModelRequest,
    ReasoningDelta,
    RecordContent,
    RecordHit,
    RecordNotFound,
    RecordRef,
    RecordReminder,
    ReminderChanges,
    ReminderStatusFilter,
    ReminderView,
    TextDelta,
)
from cicada.assistant.app.run_turn import RunTurn, TurnControl
from cicada.assistant.app.session_log import SessionLog
from cicada.assistant.app.start_turn import StartedTurn, StartTurn, StartTurnCommand
from cicada.assistant.domain.errors import (
    ConversationNotFoundError,
    ModelUnavailableError,
    TurnNotFoundError,
)
from cicada.assistant.domain.history import TurnSize
from cicada.assistant.domain.model import (
    Conversation,
    ConversationId,
    LogMessage,
    ModelBinding,
    Role,
    StopReason,
    ToolCall,
    Turn,
    TurnId,
    TurnStatus,
    Usage,
)
from tests.fakes import FakeClock, InMemoryEventLog

NOW = datetime(2026, 12, 7, 13, 5, tzinfo=UTC)
"""北京时间 2026-12-07 21:05（星期一）。"""
BINDING = ModelBinding(provider="fake", model="fake-chat", thinking=True, effort="high")


# ---------------------------------------------------------------------------
# 内存版仓储
# ---------------------------------------------------------------------------


@dataclass
class InMemoryStore:
    """三张表的内存版（存深拷贝）。"""

    conversations: dict[int, Conversation] = field(default_factory=dict)
    turns: dict[int, Turn] = field(default_factory=dict)
    messages: dict[int, LogMessage] = field(default_factory=dict)
    next_id: dict[str, int] = field(default_factory=lambda: {"c": 1, "t": 1, "m": 1})

    def new_id(self, kind: str) -> int:
        value = self.next_id[kind]
        self.next_id[kind] += 1
        return value


class InMemoryConversations:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def add(self, conversation: Conversation) -> Conversation:
        stored = copy.deepcopy(conversation)
        stored.id = self._store.new_id("c")
        self._store.conversations[stored.id] = stored
        return copy.deepcopy(stored)

    async def get(
        self, conversation_id: ConversationId, *, for_update: bool = False
    ) -> Conversation:
        found = self._store.conversations.get(conversation_id)
        if found is None or found.deleted_at is not None:
            raise ConversationNotFoundError(conversation_id)
        return copy.deepcopy(found)

    async def save(self, conversation: Conversation) -> None:
        assert conversation.id is not None
        self._store.conversations[conversation.id] = copy.deepcopy(conversation)

    async def page(self, offset: int, limit: int) -> tuple[list[ConversationSummary], int]:
        items = sorted(
            self._store.conversations.values(),
            key=lambda c: (
                c.last_turn_at is None,
                -(c.last_turn_at or NOW).timestamp(),
                -(c.id or 0),
            ),
        )
        result = [
            ConversationSummary(
                conversation=copy.deepcopy(c),
                turn_count=sum(1 for t in self._store.turns.values() if t.conversation_id == c.id),
                preview=None,
            )
            for c in items
        ]
        return result[offset : offset + limit], len(result)

    async def all(self) -> list[Conversation]:
        return [copy.deepcopy(c) for _, c in sorted(self._store.conversations.items())]


class InMemoryTurns:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def add(self, turn: Turn) -> Turn | None:
        for existing in self._store.turns.values():
            if existing.conversation_id != turn.conversation_id:
                continue
            if existing.status is TurnStatus.RUNNING and turn.status is TurnStatus.RUNNING:
                return None
            if turn.idempotency_key and existing.idempotency_key == turn.idempotency_key:
                return None
        stored = copy.deepcopy(turn)
        stored.id = self._store.new_id("t")
        self._store.turns[stored.id] = stored
        return copy.deepcopy(stored)

    async def find_by_idempotency_key(
        self, conversation_id: ConversationId, key: str
    ) -> Turn | None:
        for turn in self._store.turns.values():
            if turn.conversation_id == conversation_id and turn.idempotency_key == key:
                return copy.deepcopy(turn)
        return None

    async def get(self, turn_id: TurnId, *, for_update: bool = False) -> Turn:
        if turn_id not in self._store.turns:
            raise TurnNotFoundError(turn_id)
        return copy.deepcopy(self._store.turns[turn_id])

    async def save(self, turn: Turn) -> None:
        assert turn.id is not None
        self._store.turns[turn.id] = copy.deepcopy(turn)

    async def heartbeat(self, turn_id: TurnId, now: datetime, steps: int | None = None) -> None:
        turn = self._store.turns[turn_id]
        if turn.is_running:
            turn.heartbeat_at = now
            if steps is not None:
                turn.steps = steps

    async def reclaim_stale(
        self, cutoff: datetime, now: datetime, conversation_id: ConversationId | None = None
    ) -> list[TurnId]:
        ids = []
        for turn in self._store.turns.values():
            if conversation_id is not None and turn.conversation_id != conversation_id:
                continue
            if turn.is_running and turn.heartbeat_at < cutoff:
                turn.fail(StopReason.INTERRUPTED, "INTERNAL", "中断", now)
                ids.append(turn.id or 0)
        return ids

    async def last_completed(self, conversation_id: ConversationId, before: TurnId) -> Turn | None:
        found = [
            t
            for t in self._store.turns.values()
            if t.conversation_id == conversation_id
            and t.status is TurnStatus.COMPLETED
            and (t.id or 0) < before
        ]
        return copy.deepcopy(max(found, key=lambda t: t.id or 0)) if found else None

    async def completed_sizes(
        self, conversation_id: ConversationId, since: TurnId | None, before: TurnId
    ) -> list[TurnSize]:
        sizes = []
        for turn_id, turn in sorted(self._store.turns.items()):
            if (
                turn.conversation_id != conversation_id
                or turn.status is not TurnStatus.COMPLETED
                or turn_id >= before
                or (since is not None and turn_id < since)
            ):
                continue
            chars = sum(m.chars() for m in self._store.messages.values() if m.turn_id == turn_id)
            sizes.append(TurnSize(turn_id, chars))
        return sizes

    async def page(
        self, conversation_id: ConversationId, offset: int, limit: int
    ) -> tuple[list[Turn], int]:
        turns = [
            copy.deepcopy(t)
            for _, t in sorted(self._store.turns.items(), reverse=True)
            if t.conversation_id == conversation_id
        ]
        page = turns[offset : offset + limit]
        page.reverse()
        return page, len(turns)

    async def all_for(self, conversation_id: ConversationId) -> list[Turn]:
        return [
            copy.deepcopy(t)
            for _, t in sorted(self._store.turns.items())
            if t.conversation_id == conversation_id
        ]


class InMemoryMessages:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def add(self, message: LogMessage) -> LogMessage:
        saved = message.with_id(self._store.new_id("m"), NOW)
        self._store.messages[saved.id or 0] = saved
        return saved

    async def context(
        self, conversation_id: ConversationId, start: TurnId | None, before: TurnId
    ) -> list[LogMessage]:
        return [
            m
            for _, m in sorted(self._store.messages.items())
            if m.conversation_id == conversation_id
            and m.turn_id < before
            and (start is None or m.turn_id >= start)
            and self._store.turns[m.turn_id].status is TurnStatus.COMPLETED
        ]

    async def for_turns(self, turn_ids: Sequence[TurnId]) -> list[LogMessage]:
        wanted = set(turn_ids)
        return [m for _, m in sorted(self._store.messages.items()) if m.turn_id in wanted]


class InMemoryAssistantUoW:
    """``UnitOfWork``：写入立即生效（不模拟回滚）。"""

    def __init__(self, store: InMemoryStore) -> None:
        self.conversations = InMemoryConversations(store)
        self.turns = InMemoryTurns(store)
        self.messages = InMemoryMessages(store)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def commit(self) -> None:
        return None


# ---------------------------------------------------------------------------
# 脚本化的模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """一次模型请求的预设结果（``text`` 可以是增量列表）。"""

    text: str | Sequence[str] = ""
    reasoning: str | None = None
    tool_calls: Sequence[ToolCall] = ()
    finish_reason: str | None = None
    usage: Usage = field(default_factory=lambda: Usage(input_tokens=100, output_tokens=10))
    delay: float = 0.0


def call(call_id: str, name: str, arguments: Mapping[str, object] | str) -> ToolCall:
    """构造一个工具调用。"""
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    return ToolCall(id=call_id, name=name, arguments=raw)


class ScriptedChatModel:
    """实现 ``ChatModel``：按脚本逐步返回事件，并记下收到的每个请求。"""

    def __init__(self, steps: Sequence[Step | BaseException] = ()) -> None:
        self._steps: list[Step | BaseException] = list(steps)
        self.requests: list[ModelRequest] = []
        self.default = Step(text="好的。")

    def script(self, steps: Sequence[Step | BaseException]) -> Self:
        self._steps.extend(steps)
        return self

    async def stream(self, request: ModelRequest) -> AsyncGenerator[ModelEvent]:
        self.requests.append(request)
        item = self._steps.pop(0) if self._steps else self.default
        if isinstance(item, BaseException):
            raise item
        if item.delay:
            await asyncio.sleep(item.delay)
        if item.reasoning:
            yield ReasoningDelta(item.reasoning)
        pieces = [item.text] if isinstance(item.text, str) else list(item.text)
        for piece in pieces:
            if piece:
                yield TextDelta(piece)
        finish = item.finish_reason or ("tool_calls" if item.tool_calls else "stop")
        yield Finished(
            ModelOutput(
                text="".join(pieces),
                reasoning=item.reasoning,
                tool_calls=tuple(item.tool_calls),
                finish_reason=finish,  # type: ignore[arg-type]  # 测试脚本里写的就是合法值
                usage=item.usage,
            )
        )


class FakeCatalog:
    """``ModelCatalog``：可以切换可用状态。"""

    def __init__(self, binding: ModelBinding = BINDING) -> None:
        self.binding = binding
        self.available = True

    def current_binding(self) -> ModelBinding:
        return self.binding

    def is_available(self, binding: ModelBinding) -> bool:
        return self.available and binding == self.binding


# ---------------------------------------------------------------------------
# 跨领域端口
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredRecord:
    record_id: str
    kind: str
    title: str | None
    text: str
    created_at: datetime
    reminders: tuple[RecordReminder, ...] = ()


class FakeRecords:
    """``RecordSearch`` + ``RecordWriter``：按关键词包含匹配。"""

    def __init__(self, records: Sequence[StoredRecord] = ()) -> None:
        self.records = {r.record_id: r for r in records}
        self.searches: list[tuple[str, float]] = []
        self.saved: list[tuple[str, list[str] | None]] = []
        self.updated: list[tuple[str, str | None, str | None, list[str] | None]] = []
        self.delay = 0.0
        self.fail_with: BaseException | None = None
        self.active = 0
        self.max_active = 0

    async def search(
        self,
        query: str,
        kinds: Sequence[str] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 8,
    ) -> list[RecordHit]:
        loop = asyncio.get_running_loop()
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.searches.append((query, loop.time()))
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.fail_with is not None:
                raise self.fail_with
            hits = [
                RecordHit(
                    r.record_id, r.kind, r.title, r.text[:300], r.created_at, 1.0, r.reminders
                )
                for r in self.records.values()
                if query in r.text or query in (r.title or "")
            ]
            return hits[:limit]
        finally:
            self.active -= 1

    async def get(self, record_id: str, offset: int = 0, max_chars: int = 6000) -> RecordContent:
        record = self.records.get(record_id)
        if record is None:
            raise RecordNotFound(record_id)
        text = record.text[offset : offset + max_chars]
        end = offset + len(text)
        return RecordContent(
            record_id=record.record_id,
            kind=record.kind,
            title=record.title,
            text=text,
            offset=offset,
            next_offset=end if end < len(record.text) else None,
            total_chars=len(record.text),
            created_at=record.created_at,
            source_url=None,
            reminders=record.reminders,
        )

    async def save_text(self, text: str, tags: Sequence[str] | None = None) -> RecordRef:
        record_id = str(1000 + len(self.saved))
        self.saved.append((text, list(tags) if tags else None))
        self.records[record_id] = StoredRecord(record_id, "text", None, text, NOW)
        return RecordRef(record_id=record_id, kind="text", title=None)

    async def update(
        self,
        record_id: str,
        *,
        append_note: str | None = None,
        title: str | None = None,
        tags: Sequence[str] | None = None,
    ) -> RecordRef:
        record = self.records.get(record_id)
        if record is None:
            raise RecordNotFound(record_id)
        text = record.text
        if append_note:
            text = f"{text}\n\n{append_note}" if text else append_note
        updated = replace(
            record,
            text=text,
            title=title if title is not None else record.title,
        )
        self.records[record_id] = updated
        self.updated.append(
            (record_id, append_note, title, list(tags) if tags is not None else None)
        )
        return RecordRef(record_id=record_id, kind=updated.kind, title=updated.title)


class FakeReminderBook:
    """``ReminderBook``：时间早于「现在」60 秒以上报 ``REMINDER_IN_PAST``。"""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.reminders: dict[str, ReminderView] = {}
        self.created: list[tuple[str, str]] = []
        """(标题, source_message_id)。"""
        self.order: list[str] = []
        """调用顺序（写工具应按 tool_calls 顺序逐个执行）。"""

    async def create(
        self,
        title: str,
        fire_at: datetime,
        rrule: str | None,
        note: str | None,
        source_message_id: str,
        advance: tuple[str, ...] = (),
    ) -> ReminderView:
        self.order.append(f"create:{title}")
        if fire_at < self.clock.now() - timedelta(seconds=60):
            raise ToolDomainError("REMINDER_IN_PAST", f"提醒时间 {fire_at.isoformat()} 已经过去")
        reminder_id = str(len(self.reminders) + 1)
        view = ReminderView(
            reminder_id=reminder_id,
            title=title,
            note=note,
            status="active",
            fire_at=fire_at.astimezone(UTC),
            next_fire_at=fire_at.astimezone(UTC),
            rrule=rrule,
            advance=advance,
        )
        self.reminders[reminder_id] = view
        self.created.append((title, source_message_id))
        return view

    async def list(
        self,
        status: ReminderStatusFilter,
        start: datetime | None,
        end: datetime | None,
        limit: int,
    ) -> list[ReminderView]:
        self.order.append("list")
        return list(self.reminders.values())[:limit]

    async def update(self, reminder_id: str, changes: ReminderChanges) -> ReminderView:
        self.order.append(f"update:{reminder_id}")
        view = self.reminders.get(reminder_id)
        if view is None:
            raise ToolDomainError("REMINDER_NOT_FOUND", f"提醒 {reminder_id} 不存在")
        if changes.title is not KEEP and isinstance(changes.title, str):
            view = replace(view, title=changes.title)
        if isinstance(changes.fire_at, datetime):
            view = replace(view, fire_at=changes.fire_at, next_fire_at=changes.fire_at)
        if changes.rrule is not KEEP:
            view = replace(view, rrule=changes.rrule if isinstance(changes.rrule, str) else None)
        if isinstance(changes.advance, tuple):
            view = replace(view, advance=changes.advance)
        self.reminders[reminder_id] = view
        return view

    async def cancel(self, reminder_id: str) -> ReminderView:
        self.order.append(f"cancel:{reminder_id}")
        view = self.reminders.get(reminder_id)
        if view is None:
            raise ToolDomainError("REMINDER_NOT_FOUND", f"提醒 {reminder_id} 不存在")
        view = replace(view, status="cancelled", next_fire_at=None)
        self.reminders[reminder_id] = view
        return view


class FakeUserSettings:
    def __init__(self, timezone: str = "Asia/Shanghai") -> None:
        self.timezone = timezone

    async def timezone_name(self) -> str:
        return self.timezone


class FakeTitles:
    def __init__(self, title: str = "跑步次数") -> None:
        self.title = title
        self.calls: list[tuple[int, str, str]] = []
        self.fail = False

    async def generate(self, conversation_id: ConversationId, user_text: str, answer: str) -> str:
        self.calls.append((conversation_id, user_text, answer))
        if self.fail:
            raise ModelUnavailableError()
        return self.title


class FakeBackground:
    """``BackgroundTasks``：立即建任务，``drain()`` 等它们结束。"""

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task[None]] = []
        self.names: list[str] = []

    def spawn(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        async def run() -> None:
            await factory()

        self.names.append(name)
        self.tasks.append(asyncio.create_task(run()))

    async def drain(self) -> None:
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)


# ---------------------------------------------------------------------------
# 组装
# ---------------------------------------------------------------------------


@dataclass
class TurnRun:
    """跑完一轮的结果。"""

    started: StartedTurn
    events: list[AgentEvent]
    outcome: TurnOutcome


class Harness:
    """内存版的 assistant：脚本化模型 + 内存仓储 + 假的跨领域端口。"""

    def __init__(
        self,
        model: ScriptedChatModel | None = None,
        *,
        records: Sequence[StoredRecord] = (),
        settings: LoopSettings | None = None,
        history_budget_tokens: int = 64_000,
        extra: Callable[[AgentComponents], None] | None = None,
    ) -> None:
        self.clock = FakeClock(NOW)
        self.store = InMemoryStore()
        self.model = model or ScriptedChatModel()
        self.records = FakeRecords(records)
        self.reminders = FakeReminderBook(self.clock)
        self.events_log = InMemoryEventLog()
        self.catalog = FakeCatalog()
        self.titles = FakeTitles()
        self.background = FakeBackground()
        self.user_settings = FakeUserSettings()
        self.settings = settings or LoopSettings()
        self.codec = DataclassToolCodec()
        self.components = AgentComponents.empty()
        self.generate_title = GenerateTitle(self.uow, self.titles, self.clock)
        register_core(
            self.components,
            record_search=self.records,
            record_writer=self.records,
            reminder_book=self.reminders,
            uow=self.uow,
            events=self.events_log,
            clock=self.clock,
            generate_title=self.generate_title,
            background=self.background,
            turn_token_budget=self.settings.turn_token_budget,
        )
        if extra is not None:
            extra(self.components)
        self.components.freeze(self.codec)
        self.log = SessionLog(self.uow)
        self.loop = AgentLoop(self.model, self.log, self.components, self.codec, self.settings)
        self.run_turn = RunTurn(
            self.uow, self.loop, self.components, self.clock, record_search=self.records
        )
        self.start_turn = StartTurn(
            self.uow,
            self.components,
            self.catalog,
            self.user_settings,
            self.clock,
            history_budget_tokens=history_budget_tokens,
        )

    def uow(self) -> InMemoryAssistantUoW:
        return InMemoryAssistantUoW(self.store)

    async def new_conversation(self) -> int:
        async with self.uow() as uow:
            conversation = await uow.conversations.add(Conversation.new(BINDING, self.clock.now()))
        assert conversation.id is not None
        return conversation.id

    async def ask(
        self, text: str, conversation_id: int, control: TurnControl | None = None
    ) -> TurnRun:
        started = await self.start_turn(StartTurnCommand(conversation_id, text))
        events: list[AgentEvent] = []
        outcome = await self.run_turn(started, events.append, control)
        return TurnRun(started, events, outcome)

    def turn_messages(self, turn_id: int) -> list[LogMessage]:
        return [m for _, m in sorted(self.store.messages.items()) if m.turn_id == turn_id]

    def tool_results(self, turn_id: int) -> list[dict[str, object]]:
        return [json.loads(m.text) for m in self.turn_messages(turn_id) if m.role is Role.TOOL]
