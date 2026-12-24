"""用例：从记录 / 会话抽取记忆，以及来源删除时回收单一来源记忆（自进化详细设计 §2.3、§5）。"""

import logging

from ..domain.model import SourceRef
from .consolidate import ConsolidateCandidate
from .ports import (
    SUBJECT_MEMORY,
    Clock,
    ConversationSource,
    MemoryExtractor,
    RecordSource,
    SourceRecord,
    UnitOfWorkFactory,
    UserContext,
)

logger = logging.getLogger(__name__)

MAX_EXTRACT_TEXT_CHARS = 6000


def build_record_extract_text(record: SourceRecord) -> str | None:
    """按 §2.3 拼装抽取输入。

    - ``insight`` 记录跳过（规则 4：反思产物不回流）；
    - 文字、语音：全文（最多 6000 字）；
    - 链接、文件、图片：只用附言 + 标题 + 摘要。
    """
    if record.kind == "insight":
        return None
    if record.kind in ("text", "audio"):
        body = (record.content or record.note).strip()
        return body[:MAX_EXTRACT_TEXT_CHARS] or None
    parts: list[str] = []
    if record.note.strip():
        parts.append(f"用户附言：{record.note.strip()}")
    if record.title.strip():
        parts.append(f"标题：{record.title.strip()}")
    if record.summary.strip():
        parts.append(f"摘要：{record.summary.strip()}")
    text = "\n".join(parts).strip()
    return text[:MAX_EXTRACT_TEXT_CHARS] or None


class ExtractFromRecord:
    """任务 ``memory.extract_record``：从一条加工好的记录抽取并合并记忆。"""

    def __init__(
        self,
        *,
        records: RecordSource,
        extractor: MemoryExtractor,
        consolidator: ConsolidateCandidate,
        user: UserContext,
        clock: Clock,
    ) -> None:
        self._records = records
        self._extractor = extractor
        self._consolidator = consolidator
        self._user = user
        self._clock = clock

    async def __call__(self, record_id: int) -> int:
        """执行抽取，返回处理的候选条数。"""
        record = await self._records.get(record_id)
        if record is None:
            return 0
        text = build_record_extract_text(record)
        if not text:
            return 0
        zone = await self._user.timezone()
        now_local = self._clock.now().astimezone(zone)
        candidates = await self._extractor.extract(
            source_type=f"record:{record.kind}",
            source_id=str(record.id),
            created_at=record.captured_at.astimezone(zone).isoformat(),
            today=now_local.date().isoformat(),
            timezone=zone.key,
            text=text,
        )
        for candidate in candidates:
            ref = SourceRef(type="record", id=str(record.id), quote=candidate.evidence)
            await self._consolidator(candidate, source_ref=ref, source_time=record.captured_at)
        return len(candidates)


class ExtractFromConversation:
    """任务 ``memory.extract_conversation``：会话空闲 10 分钟后增量抽取记忆。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        conversations: ConversationSource,
        extractor: MemoryExtractor,
        consolidator: ConsolidateCandidate,
        user: UserContext,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._conversations = conversations
        self._extractor = extractor
        self._consolidator = consolidator
        self._user = user
        self._clock = clock

    async def __call__(self, conversation_id: int) -> int:
        """抽取该会话游标之后的全部已完成轮次并推进游标。"""
        async with self._uow() as uow:
            last_turn_id = await uow.cursors.get_last_turn_id(conversation_id)
        turns = await self._conversations.turns_after(conversation_id, last_turn_id)
        if not turns:
            return 0

        lines: list[str] = []
        for turn in turns:
            if turn.user_text.strip():
                lines.append(f"用户：{turn.user_text.strip()}")
            if turn.answer.strip():
                lines.append(f"助手：{turn.answer.strip()}")
        transcript = "\n\n".join(lines).strip()
        if not transcript:
            async with self._uow() as uow:
                await uow.cursors.set_last_turn_id(
                    conversation_id, turns[-1].turn_id, self._clock.now()
                )
                await uow.commit()
            return 0

        zone = await self._user.timezone()
        now_local = self._clock.now().astimezone(zone)
        last_turn = turns[-1]
        candidates = await self._extractor.extract(
            source_type="conversation",
            source_id=str(conversation_id),
            created_at=last_turn.finished_at.astimezone(zone).isoformat(),
            today=now_local.date().isoformat(),
            timezone=zone.key,
            text=transcript[-MAX_EXTRACT_TEXT_CHARS:],
        )
        for candidate in candidates:
            ref = SourceRef(type="message", id=last_turn.turn_id, quote=candidate.evidence)
            await self._consolidator(candidate, source_ref=ref, source_time=last_turn.finished_at)

        async with self._uow() as uow:
            await uow.cursors.set_last_turn_id(
                conversation_id, last_turn.turn_id, self._clock.now()
            )
            await uow.commit()
        return len(candidates)


class HandleSourceDeleted:
    """任务 ``memory.on_source_deleted``：记录被删后移除引用，仅剩该来源的非固定记忆标为 retracted。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, source_type: str, source_id: str) -> int:
        """处理来源删除，返回被标为 retracted 的记忆条数。"""
        now = self._clock.now()
        retracted = 0
        async with self._uow() as uow:
            memories = await uow.memories.list_by_source(source_type, source_id)
            for memory in memories:
                became_retracted = memory.remove_source_ref(source_type, source_id, now=now)
                await uow.memories.save(memory)
                if became_retracted and memory.id is not None:
                    retracted += 1
                    await uow.events.append(
                        "memory.memory.retracted",
                        SUBJECT_MEMORY,
                        str(memory.id),
                        {
                            "reason": "source_deleted",
                            "sourceType": source_type,
                            "sourceId": source_id,
                        },
                    )
            await uow.commit()
        return retracted
