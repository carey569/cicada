"""用例：合并一条候选记忆（自进化详细设计 §2.4）。

事务外做向量化与合并模型判断；事务内做乐观校验并落库、写事件和进化日志。
"""

import hashlib
import logging
from datetime import datetime

from ..domain.errors import InvalidMemoryError, PinnedMemoryError
from ..domain.model import (
    Memory,
    MemoryCreatedBy,
    MemoryStatus,
    SourceRef,
)
from ..domain.rules import (
    MIN_EXTRACT_CONFIDENCE,
    SIMILAR_THRESHOLD,
    FastPathOutcome,
    decide_fast_path,
)
from .ports import (
    SUBJECT_MEMORY,
    Clock,
    ConsolidationJudge,
    Embedder,
    EvolutionLogEntry,
    EvolutionLogger,
    MemoryCandidate,
    UnitOfWorkFactory,
)

logger = logging.getLogger(__name__)


def _memory_snapshot(memory: Memory) -> dict[str, object]:
    return {
        "memoryId": str(memory.id) if memory.id is not None else "",
        "kind": memory.kind.value,
        "section": memory.section,
        "content": memory.content,
        "confidence": round(memory.confidence, 4),
        "importance": memory.importance,
        "pinned": memory.pinned,
    }


def _suppress_key(target_id: int, content: str) -> str:
    digest = hashlib.sha256(f"{target_id}:{content}".encode()).hexdigest()[:16]
    return f"memory_proposal:{target_id}:{digest}"


class ConsolidateCandidate:
    """将单条抽取出的候选记忆合并进记忆库。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        embedder: Embedder,
        judge: ConsolidationJudge,
        evolutions: EvolutionLogger | None,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._embedder = embedder
        self._judge = judge
        self._evolutions = evolutions
        self._clock = clock

    async def __call__(
        self,
        candidate: MemoryCandidate,
        *,
        source_ref: SourceRef,
        source_time: datetime,
    ) -> str:
        """执行合并；返回最终动作名称（added / merged / superseded / proposed / noop）。"""
        if candidate.confidence < MIN_EXTRACT_CONFIDENCE:
            return "noop"
        try:
            draft = Memory.create(
                kind=candidate.kind,
                section=candidate.section,
                subject=candidate.subject,
                content=candidate.content,
                confidence=candidate.confidence,
                importance=candidate.importance,
                source_refs=(source_ref,),
                valid_from=candidate.valid_from,
                created_by=MemoryCreatedBy.EXTRACTOR,
                now=self._clock.now(),
            )
        except InvalidMemoryError:
            return "noop"

        embedding = await self._embedder.embed_document(draft.content)
        embed_model = self._embedder.model_id

        for _attempt in range(2):
            async with self._uow() as uow:
                similar = await uow.memories.find_similar(
                    embedding,
                    statuses=(MemoryStatus.ACTIVE, MemoryStatus.DORMANT, MemoryStatus.RETRACTED),
                    limit=5,
                    min_similarity=SIMILAR_THRESHOLD,
                    subject=draft.subject,
                )

            fast = decide_fast_path(similar)
            if fast.outcome is FastPathOutcome.IGNORE_RETRACTED:
                return "noop"
            if fast.outcome is FastPathOutcome.ADD:
                await self._insert_new(
                    draft, embedding, embed_model, source_ref, reason="抽取新记忆"
                )
                return "added"
            if fast.outcome is FastPathOutcome.DEDUPE_ACTIVE and fast.target is not None:
                merged = await self._merge_evidence_only(
                    fast.target, candidate.confidence, source_ref
                )
                if merged:
                    return "merged"
                continue

            existing = [
                item.memory
                for item in similar
                if item.memory.status in (MemoryStatus.ACTIVE, MemoryStatus.DORMANT)
            ]
            if not existing:
                await self._insert_new(
                    draft, embedding, embed_model, source_ref, reason="抽取新记忆"
                )
                return "added"

            verdict = await self._judge.judge(
                existing=existing,
                candidate=candidate,
                source_time=source_time.isoformat(),
            )
            op = verdict.op.upper()
            if op == "NOOP":
                return "noop"
            if op == "ADD" or verdict.target_id is None:
                await self._insert_new(
                    draft, embedding, embed_model, source_ref, reason=verdict.reason or "抽取新记忆"
                )
                return "added"

            target_snapshot = next((m for m in existing if m.id == verdict.target_id), None)
            if target_snapshot is None:
                await self._insert_new(
                    draft, embedding, embed_model, source_ref, reason=verdict.reason or "抽取新记忆"
                )
                return "added"

            if op == "MERGE":
                result = await self._apply_merge(
                    target_snapshot=target_snapshot,
                    merged_content=verdict.merged_content or draft.content,
                    new_confidence=candidate.confidence,
                    source_ref=source_ref,
                    reason=verdict.reason or "补充已有记忆细节",
                )
                if result is not None:
                    return result
                continue

            if op == "SUPERSEDE":
                result = await self._apply_supersede(
                    target_snapshot=target_snapshot,
                    draft=draft,
                    embedding=embedding,
                    embed_model=embed_model,
                    source_ref=source_ref,
                    source_time=source_time,
                    reason=verdict.reason or "情况更新，取代旧记忆",
                )
                if result is not None:
                    return result
                continue

            return "noop"
        return "noop"

    async def _insert_new(
        self,
        draft: Memory,
        embedding: list[float],
        embed_model: str,
        source_ref: SourceRef,
        *,
        reason: str,
    ) -> None:
        now = self._clock.now()
        draft.created_at = now
        draft.updated_at = now
        async with self._uow() as uow:
            added = await uow.memories.add(draft, embedding, embed_model)
            assert added.id is not None  # noqa: S101
            await uow.events.append(
                "memory.memory.added",
                SUBJECT_MEMORY,
                str(added.id),
                {
                    "kind": added.kind.value,
                    "section": added.section,
                    "createdBy": added.created_by.value,
                },
            )
            await uow.commit()
        if self._evolutions is not None:
            await self._evolutions.log(
                EvolutionLogEntry(
                    mechanism="memory",
                    action="memory.added",
                    target_type=SUBJECT_MEMORY,
                    target_id=str(added.id),
                    before=None,
                    after=_memory_snapshot(added),
                    reason=reason,
                    evidence=({"type": source_ref.type, "id": source_ref.id},),
                    importance="minor",
                )
            )

    async def _merge_evidence_only(
        self, target_snapshot: Memory, new_confidence: float, source_ref: SourceRef
    ) -> bool:
        assert target_snapshot.id is not None  # noqa: S101
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.memories.find(target_snapshot.id, for_update=True)
            if (
                current is None
                or current.status is not MemoryStatus.ACTIVE
                or current.content != target_snapshot.content
            ):
                return False
            current.merge_evidence(None, new_confidence, source_ref, now=now)
            await uow.memories.save(current)
            await uow.commit()
        return True

    async def _apply_merge(
        self,
        *,
        target_snapshot: Memory,
        merged_content: str,
        new_confidence: float,
        source_ref: SourceRef,
        reason: str,
    ) -> str | None:
        assert target_snapshot.id is not None  # noqa: S101
        new_embedding: list[float] | None = None
        embed_model: str | None = None
        if not target_snapshot.pinned and merged_content.strip() != target_snapshot.content:
            new_embedding = await self._embedder.embed_document(merged_content)
            embed_model = self._embedder.model_id

        now = self._clock.now()
        before = _memory_snapshot(target_snapshot)
        async with self._uow() as uow:
            current = await uow.memories.find(target_snapshot.id, for_update=True)
            if (
                current is None
                or current.status not in (MemoryStatus.ACTIVE, MemoryStatus.DORMANT)
                or current.content != target_snapshot.content
            ):
                return None
            current.merge_evidence(
                None if current.pinned else merged_content,
                new_confidence,
                source_ref,
                now=now,
            )
            await uow.memories.save(current, embedding=new_embedding, embed_model=embed_model)
            await uow.events.append(
                "memory.memory.updated",
                SUBJECT_MEMORY,
                str(current.id),
                {"kind": current.kind.value, "pinned": current.pinned},
            )
            await uow.commit()
        if self._evolutions is not None and not target_snapshot.pinned:
            await self._evolutions.log(
                EvolutionLogEntry(
                    mechanism="memory",
                    action="memory.updated",
                    target_type=SUBJECT_MEMORY,
                    target_id=str(target_snapshot.id),
                    before=before,
                    after=_memory_snapshot(current),
                    reason=reason,
                    evidence=({"type": source_ref.type, "id": source_ref.id},),
                    importance="minor",
                )
            )
        return "merged"

    async def _apply_supersede(
        self,
        *,
        target_snapshot: Memory,
        draft: Memory,
        embedding: list[float],
        embed_model: str,
        source_ref: SourceRef,
        source_time: datetime,
        reason: str,
    ) -> str | None:
        assert target_snapshot.id is not None  # noqa: S101
        if target_snapshot.pinned:
            # 固定记忆不能自动取代，生成待确认提议写入进化日志。
            if self._evolutions is not None:
                await self._evolutions.log(
                    EvolutionLogEntry(
                        mechanism="memory",
                        action="memory.update_pinned",
                        target_type=SUBJECT_MEMORY,
                        target_id=str(target_snapshot.id),
                        before=_memory_snapshot(target_snapshot),
                        after={
                            "memoryId": str(target_snapshot.id),
                            "content": draft.content,
                            "kind": draft.kind.value,
                            "section": draft.section,
                        },
                        reason=f"发现可能更新固定记忆的新证据：{reason}",
                        evidence=({"type": source_ref.type, "id": source_ref.id},),
                        status="proposed",
                        importance="major",
                        suppress_key=_suppress_key(target_snapshot.id, draft.content),
                    )
                )
            return "proposed"

        now = self._clock.now()
        draft.created_at = now
        draft.updated_at = now
        async with self._uow() as uow:
            current = await uow.memories.find(target_snapshot.id, for_update=True)
            if (
                current is None
                or current.status not in (MemoryStatus.ACTIVE, MemoryStatus.DORMANT)
                or current.content != target_snapshot.content
            ):
                return None
            if current.pinned:
                return None
            added = await uow.memories.add(draft, embedding, embed_model)
            assert added.id is not None  # noqa: S101
            try:
                current.supersede(added.id, source_time.date(), now=now)
            except PinnedMemoryError:
                return None
            await uow.memories.save(current)
            await uow.events.append(
                "memory.memory.superseded",
                SUBJECT_MEMORY,
                str(current.id),
                {"supersededBy": str(added.id)},
            )
            await uow.commit()
        if self._evolutions is not None:
            await self._evolutions.log(
                EvolutionLogEntry(
                    mechanism="memory",
                    action="memory.superseded",
                    target_type=SUBJECT_MEMORY,
                    target_id=str(current.id),
                    before=_memory_snapshot(target_snapshot),
                    after=_memory_snapshot(added),
                    reason=reason,
                    evidence=({"type": source_ref.type, "id": source_ref.id},),
                    importance="minor",
                )
            )
        return "superseded"
