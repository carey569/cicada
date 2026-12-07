"""用例：数据导出（``data_export.dump``）——把全部会话导出成 Markdown + JSON。

- ``conversations/<YYYY-MM>/<会话 ID>.md``：给人读的对话记录（时间按用户时区，按会话创建月份分目录）。
- ``conversations/conversations.json``：完整的会话日志（含工具调用、工具结果、思考内容、用量）。

导出接口（``POST /api/v1/exports``）由集成者实现，汇总各模块的 ``data_export.dump``。
"""

import json
from dataclasses import dataclass

from ..domain.model import Conversation, LogMessage, Turn, TurnStatus
from .conversations import turn_view
from .ports import Clock, UnitOfWorkFactory, UserSettings
from .snapshots import citation_to_json, reminder_to_json, rfc3339, usage_to_json
from .timefmt import local_minute, zone

ROOT = "conversations"
STATUS_TEXT = {
    TurnStatus.RUNNING: "进行中",
    TurnStatus.COMPLETED: "已完成",
    TurnStatus.FAILED: "未完成",
    TurnStatus.CANCELLED: "已停止",
}


@dataclass(frozen=True)
class _ConversationDump:
    conversation: Conversation
    turns: list[Turn]
    messages: list[LogMessage]


def _message_json(message: LogMessage) -> dict[str, object]:
    return {
        "id": str(message.id),
        "turnId": str(message.turn_id),
        "step": message.step,
        "role": message.role.value,
        "content": message.text,
        "reasoningContent": message.reasoning_content,
        "toolCalls": [
            {"id": c.id, "name": c.name, "arguments": c.arguments} for c in message.tool_calls
        ]
        or None,
        "toolCallId": message.tool_call_id,
        "usage": None if message.usage is None else usage_to_json(message.usage),
        "meta": dict(message.meta),
        "createdAt": None if message.created_at is None else rfc3339(message.created_at),
    }


def _turn_json(turn: Turn, messages: list[LogMessage]) -> dict[str, object]:
    return {
        "id": str(turn.id),
        "status": turn.status.value,
        "stopReason": None if turn.stop_reason is None else turn.stop_reason.value,
        "steps": turn.steps,
        "usage": usage_to_json(turn.usage),
        "citations": [citation_to_json(c) for c in turn.citations],
        "reminders": [reminder_to_json(r) for r in turn.reminder_refs],
        "error": None
        if turn.error_code is None
        else {"code": turn.error_code, "message": turn.error_message},
        "startedAt": rfc3339(turn.started_at),
        "finishedAt": None if turn.finished_at is None else rfc3339(turn.finished_at),
        "messages": [_message_json(m) for m in messages],
    }


def _conversation_json(dump: _ConversationDump) -> dict[str, object]:
    c = dump.conversation
    by_turn: dict[int, list[LogMessage]] = {}
    for message in dump.messages:
        by_turn.setdefault(message.turn_id, []).append(message)
    return {
        "id": str(c.id),
        "title": c.title,
        "titleSource": c.title_source.value,
        "model": {
            "provider": c.binding.provider,
            "name": c.binding.model,
            "params": c.binding.params(),
        },
        "createdAt": None if c.created_at is None else rfc3339(c.created_at),
        "lastTurnAt": None if c.last_turn_at is None else rfc3339(c.last_turn_at),
        "turns": [_turn_json(t, by_turn.get(t.id or 0, [])) for t in dump.turns],
    }


def _markdown(dump: _ConversationDump, timezone: str) -> str:
    c = dump.conversation
    by_turn: dict[int, list[LogMessage]] = {}
    for message in dump.messages:
        by_turn.setdefault(message.turn_id, []).append(message)
    lines = [f"# {c.title or '未命名对话'}", ""]
    lines.append(f"- 会话 ID：{c.id}")
    if c.created_at is not None:
        lines.append(f"- 创建时间：{local_minute(c.created_at, timezone)}")
    lines.append(f"- 模型：{c.binding.provider} / {c.binding.model}")
    for index, turn in enumerate(dump.turns, start=1):
        view = turn_view(turn, by_turn.get(turn.id or 0, []))
        lines += [
            "",
            f"## 第 {index} 轮 · {local_minute(turn.started_at, timezone)}（{STATUS_TEXT[turn.status]}）",
            "",
            f"**我**：{view.user_text}",
            "",
        ]
        if view.answer:
            lines.append(f"**Cicada**：{view.answer}")
        elif view.error_message:
            lines.append(f"**Cicada**：（{view.error_message}）")
        if view.citations:
            lines += ["", "引用："]
            lines += [f"- [#{r.record_id}] {r.title}" for r in view.citations]
        if view.reminders:
            lines += ["", "提醒："]
            for ref in view.reminders:
                when = (
                    ""
                    if ref.next_fire_at is None
                    else f"（{local_minute(ref.next_fire_at, timezone)}）"
                )
                lines.append(f"- {ref.title}{when}")
    return "\n".join(lines) + "\n"


class ExportConversations:
    """``data_export.dump``：``async () -> list[tuple[zip 内相对路径, 内容]]``。"""

    def __init__(self, uow: UnitOfWorkFactory, settings: UserSettings, clock: Clock) -> None:
        self._uow = uow
        self._settings = settings
        self._clock = clock

    async def __call__(self) -> list[tuple[str, bytes]]:
        """导出全部未删除的会话。"""
        timezone = await self._settings.timezone_name()
        dumps: list[_ConversationDump] = []
        async with self._uow() as uow:
            for conversation in await uow.conversations.all():
                if conversation.id is None:  # pragma: no cover
                    continue
                turns = await uow.turns.all_for(conversation.id)
                messages = await uow.messages.for_turns([t.id for t in turns if t.id is not None])
                dumps.append(_ConversationDump(conversation, turns, messages))
        files: list[tuple[str, bytes]] = []
        tz = zone(timezone)
        for dump in dumps:
            created = dump.conversation.created_at or self._clock.now()
            month = created.astimezone(tz).strftime("%Y-%m")
            path = f"{ROOT}/{month}/{dump.conversation.id}.md"
            files.append((path, _markdown(dump, timezone).encode()))
        document = {
            "exportedAt": rfc3339(self._clock.now()),
            "timezone": timezone,
            "conversations": [_conversation_json(d) for d in dumps],
        }
        files.append(
            (
                f"{ROOT}/conversations.json",
                json.dumps(document, ensure_ascii=False, indent=2).encode(),
            )
        )
        return files
