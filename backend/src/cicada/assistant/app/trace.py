"""对话轨迹查询（``GET /conversations/{id}/trace``）与给 memory / evolution 用的只读轮次视图。"""

from dataclasses import dataclass
from datetime import datetime

from ..domain.model import ConversationId, LogMessage, Role, TurnId, TurnStatus
from .conversations import turn_view
from .ports import UnitOfWorkFactory


@dataclass(frozen=True)
class TraceToolItem:
    """轨迹里的一次工具调用。"""

    name: str
    label: str
    ok: bool
    duration_ms: int | None


@dataclass(frozen=True)
class TraceStepItem:
    """轨迹里的单步模型请求。"""

    step: int
    model: str
    input_tokens: int
    cache_hit_tokens: int
    output_tokens: int
    reasoning_tokens: int
    tools: tuple[TraceToolItem, ...]


@dataclass(frozen=True)
class TraceTurnItem:
    """轨迹里的一轮对话。"""

    turn_id: TurnId
    status: str
    user_text: str
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    steps: tuple[TraceStepItem, ...]


@dataclass(frozen=True)
class ConversationTrace:
    """整个会话的执行轨迹。"""

    conversation_id: ConversationId
    model: str
    turns: tuple[TraceTurnItem, ...]


@dataclass(frozen=True)
class CompletedTurnBrief:
    """给 memory / evolution 消费的已完成轮次摘要。"""

    turn_id: str
    conversation_id: str
    user_text: str
    answer: str
    finished_at: datetime


@dataclass(frozen=True)
class TurnFeedbackPair:
    """给 feedback 分类用的（上一轮回答 + 本轮用户消息）。"""

    turn_id: str
    conversation_id: str
    user_text: str
    previous_turn_id: str | None
    previous_user_text: str | None
    previous_answer: str | None


class GetConversationTrace:
    """读取会话的每轮步骤、token 用量与工具调用耗时（自进化详细设计 §6）。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, conversation_id: ConversationId) -> ConversationTrace:
        """执行。"""
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id)
            turns, _ = await uow.turns.page(conversation_id, 0, 50)
            ids = [t.id for t in turns if t.id is not None]
            messages = await uow.messages.for_turns(ids) if ids else []

        by_turn: dict[TurnId, list[LogMessage]] = {}
        for msg in messages:
            by_turn.setdefault(msg.turn_id, []).append(msg)

        trace_turns: list[TraceTurnItem] = []
        for turn in turns:
            if turn.id is None:
                continue
            msgs = by_turn.get(turn.id, [])
            user_text = ""
            by_step: dict[int, list[LogMessage]] = {}
            for msg in msgs:
                if msg.role is Role.USER:
                    raw = msg.meta.get("userText")
                    user_text = raw if isinstance(raw, str) else msg.text
                elif msg.step > 0:
                    by_step.setdefault(msg.step, []).append(msg)

            steps: list[TraceStepItem] = []
            for step_num in sorted(by_step):
                step_msgs = by_step[step_num]
                assistant_msg = next((m for m in step_msgs if m.role is Role.ASSISTANT), None)
                usage = assistant_msg.usage if assistant_msg is not None else None
                tools: list[TraceToolItem] = []
                for m in step_msgs:
                    if m.role is Role.TOOL and not m.meta.get("skipped"):
                        dur = m.meta.get("durationMs")
                        tools.append(
                            TraceToolItem(
                                name=str(m.meta.get("tool") or ""),
                                label=str(m.meta.get("label") or ""),
                                ok=bool(m.meta.get("ok")),
                                duration_ms=int(dur) if isinstance(dur, int | float) else None,
                            )
                        )
                steps.append(
                    TraceStepItem(
                        step=step_num,
                        model=conversation.binding.model,
                        input_tokens=usage.input_tokens if usage is not None else 0,
                        cache_hit_tokens=usage.cache_hit_tokens if usage is not None else 0,
                        output_tokens=usage.output_tokens if usage is not None else 0,
                        reasoning_tokens=usage.reasoning_tokens if usage is not None else 0,
                        tools=tuple(tools),
                    )
                )

            duration_ms: int | None = None
            if turn.finished_at is not None:
                duration_ms = max(
                    0, int((turn.finished_at - turn.started_at).total_seconds() * 1000)
                )
            trace_turns.append(
                TraceTurnItem(
                    turn_id=turn.id,
                    status=turn.status.value,
                    user_text=user_text,
                    started_at=turn.started_at,
                    finished_at=turn.finished_at,
                    duration_ms=duration_ms,
                    steps=tuple(steps),
                )
            )
        return ConversationTrace(
            conversation_id=conversation_id,
            model=conversation.binding.model,
            turns=tuple(trace_turns),
        )


class ReadConversationTurns:
    """导出给 memory / evolution 使用的只读会话查询。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def turns_after(
        self, conversation_id: ConversationId, after_turn_id: str | None
    ) -> list[CompletedTurnBrief]:
        """读取某会话在 ``after_turn_id`` 之后的全部已完成轮次。"""
        cutoff = int(after_turn_id) if after_turn_id and after_turn_id.isdigit() else 0
        async with self._uow() as uow:
            turns, _ = await uow.turns.page(conversation_id, 0, 100)
            completed = [
                t
                for t in turns
                if t.status is TurnStatus.COMPLETED and t.id is not None and t.id > cutoff
            ]
            if not completed:
                return []
            ids = [t.id for t in completed if t.id is not None]
            messages = await uow.messages.for_turns(ids)
        by_turn: dict[TurnId, list[LogMessage]] = {}
        for m in messages:
            by_turn.setdefault(m.turn_id, []).append(m)
        result: list[CompletedTurnBrief] = []
        for turn in completed:
            if turn.id is None or turn.finished_at is None:
                continue
            view = turn_view(turn, by_turn.get(turn.id, []))
            result.append(
                CompletedTurnBrief(
                    turn_id=str(turn.id),
                    conversation_id=str(conversation_id),
                    user_text=view.user_text,
                    answer=view.answer,
                    finished_at=turn.finished_at,
                )
            )
        return result

    async def turn_pair(
        self, conversation_id: ConversationId, turn_id: TurnId
    ) -> TurnFeedbackPair | None:
        """取本轮的用户消息以及紧邻的上一轮问答（供反馈分类用）。"""
        async with self._uow() as uow:
            turns, _ = await uow.turns.page(conversation_id, 0, 100)
            completed = [t for t in turns if t.status is TurnStatus.COMPLETED and t.id is not None]
            idx = next((i for i, t in enumerate(completed) if t.id == turn_id), None)
            if idx is None:
                return None
            current = completed[idx]
            previous = completed[idx - 1] if idx > 0 else None
            ids = [t.id for t in (previous, current) if t is not None and t.id is not None]
            messages = await uow.messages.for_turns(ids)
        by_turn: dict[TurnId, list[LogMessage]] = {}
        for m in messages:
            by_turn.setdefault(m.turn_id, []).append(m)
        assert current.id is not None  # noqa: S101
        cur_view = turn_view(current, by_turn.get(current.id, []))
        prev_view = (
            turn_view(previous, by_turn.get(previous.id, []))
            if previous is not None and previous.id is not None
            else None
        )
        return TurnFeedbackPair(
            turn_id=str(current.id),
            conversation_id=str(conversation_id),
            user_text=cur_view.user_text,
            previous_turn_id=str(prev_view.id) if prev_view is not None else None,
            previous_user_text=prev_view.user_text if prev_view is not None else None,
            previous_answer=prev_view.answer if prev_view is not None else None,
        )

    async def recent_conversations_digest(
        self, since: datetime, until: datetime
    ) -> list[tuple[str, str]]:
        """返回时间窗口内有活动的会话 ``[(title, last_turn_at_iso)]``（每日小结用）。"""
        async with self._uow() as uow:
            items, _ = await uow.conversations.page(0, 30)
        digest: list[tuple[str, str]] = []
        for item in items:
            last_turn = item.conversation.last_turn_at
            if last_turn is not None and since <= last_turn < until:
                title = item.conversation.title or item.preview or "未命名对话"
                digest.append((title, last_turn.isoformat()))
        return digest
