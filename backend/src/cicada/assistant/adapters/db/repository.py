"""assistant 仓储的 SQLAlchemy 实现：只做 ORM 行 ↔ 领域对象的转换和查询。

``messages.content`` 是中性格式的部件列表：Phase 0 只有文本部件 ``[{"type": "text", "text": "…"}]``，
只调用工具的助手消息为 ``[]``。
"""

from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.assistant.app.conversations import preview_of
from cicada.assistant.app.ports import ConversationSummary
from cicada.assistant.app.snapshots import (
    citation_from_json,
    citation_to_json,
    reminder_from_json,
    reminder_to_json,
    usage_from_json,
)
from cicada.assistant.app.start_turn import INTERRUPTED_MESSAGE
from cicada.assistant.domain.errors import ConversationNotFoundError, TurnNotFoundError
from cicada.assistant.domain.history import TurnSize
from cicada.assistant.domain.model import (
    CitationRef,
    Conversation,
    ConversationId,
    LogMessage,
    ModelBinding,
    ReminderRef,
    Role,
    StopReason,
    TitleSource,
    ToolCall,
    Turn,
    TurnId,
    TurnStatus,
    Usage,
)
from cicada.platform.jsonvalue import JsonValue

from .models import ConversationRow, MessageRow, TurnRow


def _mapping(value: JsonValue | None) -> dict[str, object]:
    return dict(value) if isinstance(value, dict) else {}


def _items(value: JsonValue | None) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [dict(v) for v in value if isinstance(v, dict)]


# ---------------------------------------------------------------------------
# 转换
# ---------------------------------------------------------------------------


def _to_conversation(row: ConversationRow) -> Conversation:
    params = _mapping(row.model_params)
    effort = params.get("effort")
    return Conversation(
        binding=ModelBinding(
            provider=row.provider,
            model=row.model,
            thinking=bool(params.get("thinking")),
            effort=effort if isinstance(effort, str) else None,
        ),
        id=row.id,
        title=row.title,
        title_source=TitleSource(row.title_source),
        context_start_turn_id=row.context_start_turn_id,
        last_turn_at=row.last_turn_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        deleted_at=row.deleted_at,
    )


def _apply_conversation(row: ConversationRow, conversation: Conversation) -> None:
    row.title = conversation.title
    row.title_source = conversation.title_source.value
    row.provider = conversation.binding.provider
    row.model = conversation.binding.model
    params: dict[str, JsonValue] = {"thinking": conversation.binding.thinking}
    if conversation.binding.effort is not None:
        params["effort"] = conversation.binding.effort
    row.model_params = params
    row.context_start_turn_id = conversation.context_start_turn_id
    row.last_turn_at = conversation.last_turn_at
    row.deleted_at = conversation.deleted_at
    if conversation.created_at is not None:
        row.created_at = conversation.created_at
    if conversation.updated_at is not None:
        row.updated_at = conversation.updated_at


def _citations(value: JsonValue) -> tuple[CitationRef, ...]:
    refs = (citation_from_json(item) for item in _items(value))
    return tuple(r for r in refs if r is not None)


def _reminders(value: JsonValue) -> tuple[ReminderRef, ...]:
    refs = (reminder_from_json(item) for item in _items(value))
    return tuple(r for r in refs if r is not None)


def _to_turn(row: TurnRow) -> Turn:
    usage, last_input = usage_from_json(_mapping(row.usage))
    return Turn(
        id=row.id,
        conversation_id=row.conversation_id,
        status=TurnStatus(row.status),
        stop_reason=None if row.stop_reason is None else StopReason(row.stop_reason),
        idempotency_key=row.idempotency_key,
        steps=row.steps,
        system_prompt=row.system_prompt,
        tools_digest=row.tools_digest,
        usage=usage,
        last_input_tokens=last_input,
        citations=_citations(row.citations),
        reminder_refs=_reminders(row.reminder_refs),
        error_code=row.error_code,
        error_message=row.error_message,
        started_at=row.started_at,
        heartbeat_at=row.heartbeat_at,
        finished_at=row.finished_at,
    )


def _usage_json(usage: Usage, last_input_tokens: int | None = None) -> dict[str, JsonValue]:
    data: dict[str, JsonValue] = {
        "inputTokens": usage.input_tokens,
        "cacheHitTokens": usage.cache_hit_tokens,
        "outputTokens": usage.output_tokens,
        "reasoningTokens": usage.reasoning_tokens,
    }
    if last_input_tokens is not None:
        data["lastInputTokens"] = last_input_tokens
    return data


def _turn_values(turn: Turn) -> dict[str, object]:
    return {
        "conversation_id": turn.conversation_id,
        "status": turn.status.value,
        "stop_reason": None if turn.stop_reason is None else turn.stop_reason.value,
        "idempotency_key": turn.idempotency_key,
        "steps": turn.steps,
        "system_prompt": turn.system_prompt,
        "tools_digest": turn.tools_digest,
        "usage": _usage_json(turn.usage, turn.last_input_tokens),
        "citations": [citation_to_json(c) for c in turn.citations],
        "reminder_refs": [reminder_to_json(r) for r in turn.reminder_refs],
        "error_code": turn.error_code,
        "error_message": turn.error_message,
        "started_at": turn.started_at,
        "heartbeat_at": turn.heartbeat_at,
        "finished_at": turn.finished_at,
    }


def content_parts(message_text: str) -> list[JsonValue]:
    """正文 → 中性格式的部件列表。"""
    return [{"type": "text", "text": message_text}] if message_text else []


def parts_text(content: JsonValue) -> str:
    """部件列表 → 正文（拼接全部文本部件）。"""
    texts: list[str] = []
    for part in _items(content):
        value = part.get("text")
        if part.get("type") == "text" and isinstance(value, str):
            texts.append(value)
    return "".join(texts)


def _to_message(row: MessageRow) -> LogMessage:
    calls = tuple(
        ToolCall(
            id=str(c.get("id", "")),
            name=str(c.get("name", "")),
            arguments=str(c.get("arguments", "")),
        )
        for c in _items(row.tool_calls)
    )
    usage = None
    if isinstance(row.usage, dict):
        usage, _ = usage_from_json(_mapping(row.usage))
    return LogMessage(
        id=row.id,
        conversation_id=row.conversation_id,
        turn_id=row.turn_id,
        step=row.step,
        role=Role(row.role),
        text=parts_text(row.content),
        reasoning_content=row.reasoning_content,
        tool_calls=calls,
        tool_call_id=row.tool_call_id,
        usage=usage,
        meta=_mapping(row.meta),
        created_at=row.created_at,
    )


def _json_meta(meta: Mapping[str, object]) -> JsonValue:
    result: dict[str, JsonValue] = {}
    for key, value in meta.items():
        if value is None or isinstance(value, str | int | float | bool):
            result[key] = value
        else:
            result[key] = str(value)
    return result


# ---------------------------------------------------------------------------
# 仓储
# ---------------------------------------------------------------------------


class SqlConversationRepository:
    """``conversations`` 表。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, conversation: Conversation) -> Conversation:
        """插入。"""
        row = ConversationRow()
        _apply_conversation(row, conversation)
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return _to_conversation(row)

    async def get(
        self, conversation_id: ConversationId, *, for_update: bool = False
    ) -> Conversation:
        """按 ID 取；不存在或已删除抛 ``ConversationNotFoundError``。"""
        stmt = select(ConversationRow).where(
            ConversationRow.id == conversation_id, ConversationRow.deleted_at.is_(None)
        )
        if for_update:
            stmt = stmt.with_for_update()
        row = (
            await self._session.execute(stmt.execution_options(populate_existing=True))
        ).scalar_one_or_none()
        if row is None:
            raise ConversationNotFoundError(conversation_id)
        return _to_conversation(row)

    async def save(self, conversation: Conversation) -> None:
        """保存修改。"""
        if conversation.id is None:
            raise ValueError("保存前会话必须有 ID")
        row = await self._session.get(ConversationRow, conversation.id)
        if row is None:
            raise ConversationNotFoundError(conversation.id)
        _apply_conversation(row, conversation)
        await self._session.flush()

    async def page(self, offset: int, limit: int) -> tuple[list[ConversationSummary], int]:
        """按 ``last_turn_at`` 倒序（NULL 在后）、同时间按 ID 倒序分页。"""
        turn_count = (
            select(func.count())
            .select_from(TurnRow)
            .where(TurnRow.conversation_id == ConversationRow.id)
            .scalar_subquery()
        )
        preview = (
            select(MessageRow.content)
            .join(TurnRow, TurnRow.id == MessageRow.turn_id)
            .where(
                MessageRow.conversation_id == ConversationRow.id,
                MessageRow.role == Role.ASSISTANT.value,
                TurnRow.status == TurnStatus.COMPLETED.value,
                func.jsonb_array_length(MessageRow.content) > 0,
            )
            .order_by(MessageRow.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        stmt = (
            select(ConversationRow, turn_count.label("turn_count"), preview.label("preview"))
            .where(ConversationRow.deleted_at.is_(None))
            .order_by(ConversationRow.last_turn_at.desc().nulls_last(), ConversationRow.id.desc())
            .offset(offset)
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        total = await self._session.scalar(
            select(func.count())
            .select_from(ConversationRow)
            .where(ConversationRow.deleted_at.is_(None))
        )
        items = [
            ConversationSummary(
                conversation=_to_conversation(row[0]),
                turn_count=int(row[1] or 0),
                preview=preview_of(parts_text(row[2])),
            )
            for row in rows
        ]
        return items, int(total or 0)

    async def all(self) -> list[Conversation]:
        """全部未删除的会话。"""
        rows = await self._session.scalars(
            select(ConversationRow)
            .where(ConversationRow.deleted_at.is_(None))
            .order_by(ConversationRow.id)
        )
        return [_to_conversation(r) for r in rows]


_COMPLETED_SIZES = """
SELECT t.id AS turn_id,
       COALESCE(SUM(
         COALESCE((SELECT SUM(char_length(p->>'text'))
                     FROM jsonb_array_elements(m.content) AS p), 0)
         + COALESCE(char_length(m.reasoning_content), 0)
         + COALESCE((SELECT SUM(char_length(c->>'name') + char_length(c->>'arguments'))
                       FROM jsonb_array_elements(COALESCE(m.tool_calls, '[]'::jsonb)) AS c), 0)
       ), 0) AS chars
  FROM turns AS t
  LEFT JOIN messages AS m ON m.turn_id = t.id
 WHERE t.conversation_id = :conversation_id
   AND t.status = 'completed'
   AND t.id < :before
   {since}
 GROUP BY t.id
 ORDER BY t.id
"""


class SqlTurnRepository:
    """``turns`` 表。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, turn: Turn) -> Turn | None:
        """插入；唯一索引冲突（已有 running 轮次、幂等键已用过）时不插入，返回 None。"""
        stmt = (
            insert(TurnRow)
            .values(**_turn_values(turn))
            .on_conflict_do_nothing()
            .returning(TurnRow.id)
        )
        new_id = (await self._session.execute(stmt)).scalar_one_or_none()
        if new_id is None:
            return None
        return await self.get(new_id)

    async def find_by_idempotency_key(
        self, conversation_id: ConversationId, key: str
    ) -> Turn | None:
        """按幂等键找。"""
        row = await self._session.scalar(
            select(TurnRow).where(
                TurnRow.conversation_id == conversation_id, TurnRow.idempotency_key == key
            )
        )
        return None if row is None else _to_turn(row)

    async def get(self, turn_id: TurnId, *, for_update: bool = False) -> Turn:
        """按 ID 取；不存在抛 ``TurnNotFoundError``。"""
        stmt = select(TurnRow).where(TurnRow.id == turn_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (
            await self._session.execute(stmt.execution_options(populate_existing=True))
        ).scalar_one_or_none()
        if row is None:
            raise TurnNotFoundError(turn_id)
        return _to_turn(row)

    async def save(self, turn: Turn) -> None:
        """保存修改。"""
        if turn.id is None:
            raise ValueError("保存前轮次必须有 ID")
        row = await self._session.get(TurnRow, turn.id)
        if row is None:
            raise TurnNotFoundError(turn.id)
        for key, value in _turn_values(turn).items():
            setattr(row, key, value)
        await self._session.flush()

    async def heartbeat(self, turn_id: TurnId, now: datetime, steps: int | None = None) -> None:
        """只更新进行中的轮次。"""
        values: dict[str, object] = {"heartbeat_at": now}
        if steps is not None:
            values["steps"] = steps
        await self._session.execute(
            update(TurnRow)
            .where(TurnRow.id == turn_id, TurnRow.status == TurnStatus.RUNNING.value)
            .values(**values)
        )

    async def reclaim_stale(
        self, cutoff: datetime, now: datetime, conversation_id: ConversationId | None = None
    ) -> list[TurnId]:
        """心跳超时的 running 轮次 → ``failed / interrupted``。"""
        stmt = update(TurnRow).where(
            TurnRow.status == TurnStatus.RUNNING.value, TurnRow.heartbeat_at < cutoff
        )
        if conversation_id is not None:
            stmt = stmt.where(TurnRow.conversation_id == conversation_id)
        result = await self._session.execute(
            stmt.values(
                status=TurnStatus.FAILED.value,
                stop_reason=StopReason.INTERRUPTED.value,
                error_code="INTERNAL",
                error_message=INTERRUPTED_MESSAGE,
                finished_at=now,
            ).returning(TurnRow.id)
        )
        return [int(r) for r in result.scalars()]

    async def last_completed(self, conversation_id: ConversationId, before: TurnId) -> Turn | None:
        """``before`` 之前最后一个完成的轮次。"""
        row = await self._session.scalar(
            select(TurnRow)
            .where(
                TurnRow.conversation_id == conversation_id,
                TurnRow.status == TurnStatus.COMPLETED.value,
                TurnRow.id < before,
            )
            .order_by(TurnRow.id.desc())
            .limit(1)
        )
        return None if row is None else _to_turn(row)

    async def completed_sizes(
        self, conversation_id: ConversationId, since: TurnId | None, before: TurnId
    ) -> list[TurnSize]:
        """已完成轮次的消息字符数（正文 + 思考 + 工具名和参数）。"""
        params: dict[str, object] = {"conversation_id": conversation_id, "before": before}
        since_clause = ""
        if since is not None:
            since_clause = "AND t.id >= :since"
            params["since"] = since
        rows = await self._session.execute(
            text(_COMPLETED_SIZES.format(since=since_clause)), params
        )
        return [TurnSize(turn_id=int(r.turn_id), chars=int(r.chars)) for r in rows]

    async def page(
        self, conversation_id: ConversationId, offset: int, limit: int
    ) -> tuple[list[Turn], int]:
        """从最新的往前取；本页按 ID 从旧到新。"""
        rows = await self._session.scalars(
            select(TurnRow)
            .where(TurnRow.conversation_id == conversation_id)
            .order_by(TurnRow.id.desc())
            .offset(offset)
            .limit(limit)
        )
        turns = [_to_turn(r) for r in rows]
        turns.reverse()
        total = await self._session.scalar(
            select(func.count())
            .select_from(TurnRow)
            .where(TurnRow.conversation_id == conversation_id)
        )
        return turns, int(total or 0)

    async def all_for(self, conversation_id: ConversationId) -> list[Turn]:
        """一个会话的全部轮次。"""
        rows = await self._session.scalars(
            select(TurnRow).where(TurnRow.conversation_id == conversation_id).order_by(TurnRow.id)
        )
        return [_to_turn(r) for r in rows]


class SqlMessageRepository:
    """``messages`` 表（只追加）。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, message: LogMessage) -> LogMessage:
        """追加一条。"""
        row = MessageRow(
            conversation_id=message.conversation_id,
            turn_id=message.turn_id,
            step=message.step,
            role=message.role.value,
            content=content_parts(message.text),
            reasoning_content=message.reasoning_content,
            tool_calls=[
                {"id": c.id, "name": c.name, "arguments": c.arguments} for c in message.tool_calls
            ]
            or None,
            tool_call_id=message.tool_call_id,
            usage=None if message.usage is None else _usage_json(message.usage),
            meta=_json_meta(message.meta),
        )
        if message.created_at is not None:
            row.created_at = message.created_at
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return _to_message(row)

    async def context(
        self, conversation_id: ConversationId, start: TurnId | None, before: TurnId
    ) -> list[LogMessage]:
        """``[start, before)`` 之间已完成轮次的消息。"""
        stmt = (
            select(MessageRow)
            .join(TurnRow, TurnRow.id == MessageRow.turn_id)
            .where(
                MessageRow.conversation_id == conversation_id,
                TurnRow.status == TurnStatus.COMPLETED.value,
                MessageRow.turn_id < before,
            )
        )
        if start is not None:
            stmt = stmt.where(MessageRow.turn_id >= start)
        rows = await self._session.scalars(stmt.order_by(MessageRow.id))
        return [_to_message(r) for r in rows]

    async def for_turns(self, turn_ids: Sequence[TurnId]) -> list[LogMessage]:
        """这些轮次的全部消息。"""
        if not turn_ids:
            return []
        rows = await self._session.scalars(
            select(MessageRow).where(MessageRow.turn_id.in_(list(turn_ids))).order_by(MessageRow.id)
        )
        return [_to_message(r) for r in rows]
