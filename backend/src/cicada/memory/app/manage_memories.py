"""用例：记忆的增删改查、确认、检索、对话 ``remember`` 以及进化日志回滚。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from ..domain.errors import InvalidMemoryError, MemoryNotActiveError
from ..domain.model import (
    Memory,
    MemoryCreatedBy,
    MemoryId,
    MemoryKind,
    MemoryStatus,
    SourceRef,
    default_section_for_kind,
)
from ..domain.rules import memory_score
from .ports import (
    SUBJECT_MEMORY,
    Clock,
    Embedder,
    MemoryQuery,
    UnitOfWorkFactory,
)


@dataclass(frozen=True)
class MemoryPage:
    """记忆列表一页。"""

    items: tuple[Memory, ...]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True)
class CreateMemoryCommand:
    """手动新建一条记忆（自动固定）。"""

    content: str
    kind: MemoryKind = MemoryKind.FACT
    section: str | None = None
    subject: str | None = None
    importance: int = 4
    pinned: bool = True
    valid_from: date | None = None


@dataclass(frozen=True)
class UpdateMemoryCommand:
    """手动编辑一条记忆。"""

    memory_id: MemoryId
    content: str | None = None
    kind: MemoryKind | None = None
    section: str | None = None
    subject: str | None = None
    importance: int | None = None
    pinned: bool | None = None


@dataclass(frozen=True)
class RememberCommand:
    """对话 ``remember`` 工具或反馈事实纠正：直接写固定记忆，冲突的相似旧记忆标为 superseded。"""

    content: str
    kind: MemoryKind
    section: str | None = None
    source_refs: Sequence[SourceRef] = ()
    created_by: MemoryCreatedBy = MemoryCreatedBy.USER


@dataclass(frozen=True)
class RememberResult:
    """``remember`` 的返回。"""

    memory: Memory
    superseded_ids: tuple[MemoryId, ...] = ()


@dataclass(frozen=True)
class MemoryHit:
    """检索命中的一条记忆及综合得分。"""

    memory: Memory
    score: float


class ListMemories:
    """分页筛选记忆。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, query: MemoryQuery) -> MemoryPage:
        """执行。"""
        if query.page < 1 or query.page_size < 1:
            raise InvalidMemoryError("分页参数不正确")
        async with self._uow() as uow:
            items, total = await uow.memories.list_page(query)
        return MemoryPage(
            items=tuple(items), total=total, page=query.page, page_size=query.page_size
        )


class CreateMemory:
    """用户手动添加一条记忆。"""

    def __init__(self, *, uow: UnitOfWorkFactory, embedder: Embedder, clock: Clock) -> None:
        self._uow = uow
        self._embedder = embedder
        self._clock = clock

    async def __call__(self, cmd: CreateMemoryCommand) -> Memory:
        """执行。"""
        now = self._clock.now()
        memory = Memory.create(
            kind=cmd.kind,
            section=cmd.section or default_section_for_kind(cmd.kind),
            subject=cmd.subject,
            content=cmd.content,
            confidence=1.0 if cmd.pinned else 0.9,
            importance=cmd.importance,
            pinned=cmd.pinned,
            valid_from=cmd.valid_from,
            created_by=MemoryCreatedBy.USER,
            now=now,
        )
        embedding = await self._embedder.embed_document(memory.content)
        async with self._uow() as uow:
            added = await uow.memories.add(memory, embedding, self._embedder.model_id)
            assert added.id is not None  # noqa: S101
            await uow.events.append(
                "memory.memory.added",
                SUBJECT_MEMORY,
                str(added.id),
                {"kind": added.kind.value, "section": added.section, "createdBy": "user"},
            )
            await uow.commit()
        return added


class UpdateMemory:
    """用户手动编辑一条记忆（改内容时重新向量化并自动固定）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, embedder: Embedder, clock: Clock) -> None:
        self._uow = uow
        self._embedder = embedder
        self._clock = clock

    async def __call__(self, cmd: UpdateMemoryCommand) -> Memory:
        """执行。"""
        new_embedding: list[float] | None = None
        embed_model: str | None = None
        if cmd.content is not None:
            cleaned = " ".join(cmd.content.split())
            if not cleaned:
                raise InvalidMemoryError("记忆内容不能为空")
            new_embedding = await self._embedder.embed_document(cleaned)
            embed_model = self._embedder.model_id

        now = self._clock.now()
        async with self._uow() as uow:
            memory = await uow.memories.get(cmd.memory_id, for_update=True)
            if memory.status not in (MemoryStatus.ACTIVE, MemoryStatus.DORMANT):
                raise MemoryNotActiveError(cmd.memory_id, memory.status.value)
            was_pinned = memory.pinned
            memory.edit_by_user(
                content=cmd.content,
                kind=cmd.kind,
                section=cmd.section,
                subject=cmd.subject,
                importance=cmd.importance,
                pinned=cmd.pinned,
                now=now,
            )
            await uow.memories.save(memory, embedding=new_embedding, embed_model=embed_model)
            event_type = "memory.memory.updated"
            if memory.pinned and not was_pinned:
                event_type = "memory.memory.pinned"
            elif not memory.pinned and was_pinned:
                event_type = "memory.memory.unpinned"
            await uow.events.append(
                event_type,
                SUBJECT_MEMORY,
                str(cmd.memory_id),
                {"pinned": memory.pinned, "section": memory.section},
            )
            await uow.commit()
        return memory


class DeleteMemory:
    """用户删除一条记忆（标为 retracted，之后自动抽取不再加回）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, memory_id: MemoryId) -> None:
        """执行。"""
        now = self._clock.now()
        async with self._uow() as uow:
            memory = await uow.memories.get(memory_id, for_update=True)
            memory.retract(now=now)
            await uow.memories.save(memory)
            await uow.events.append(
                "memory.memory.retracted",
                SUBJECT_MEMORY,
                str(memory_id),
                {"reason": "user_delete"},
            )
            await uow.commit()


class ConfirmMemory:
    """用户确认一条自动抽取的记忆：恢复 active 并设为固定记忆。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, memory_id: MemoryId) -> Memory:
        """执行。"""
        now = self._clock.now()
        async with self._uow() as uow:
            memory = await uow.memories.get(memory_id, for_update=True)
            if memory.status not in (MemoryStatus.ACTIVE, MemoryStatus.DORMANT):
                raise MemoryNotActiveError(memory_id, memory.status.value)
            memory.confirm(now=now)
            await uow.memories.save(memory)
            await uow.events.append(
                "memory.memory.pinned",
                SUBJECT_MEMORY,
                str(memory_id),
                {"confirmed": True},
            )
            await uow.commit()
        return memory


class Remember:
    """写入固定记忆（供 ``remember`` 工具与事实纠正反馈调用）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, embedder: Embedder, clock: Clock) -> None:
        self._uow = uow
        self._embedder = embedder
        self._clock = clock

    async def __call__(self, cmd: RememberCommand) -> RememberResult:
        """写入固定记忆；若存在高相似（≥ 0.92）旧 active 记忆则将其标为 superseded。"""
        now = self._clock.now()
        memory = Memory.create(
            kind=cmd.kind,
            section=cmd.section or default_section_for_kind(cmd.kind),
            content=cmd.content,
            confidence=1.0,
            importance=4,
            pinned=True,
            source_refs=cmd.source_refs,
            valid_from=now.date(),
            created_by=cmd.created_by,
            now=now,
        )
        embedding = await self._embedder.embed_document(memory.content)
        superseded: list[MemoryId] = []
        async with self._uow() as uow:
            similar = await uow.memories.find_similar(
                embedding,
                statuses=(MemoryStatus.ACTIVE,),
                limit=5,
                min_similarity=0.92,
                kinds=(cmd.kind,),
            )
            added = await uow.memories.add(memory, embedding, self._embedder.model_id)
            assert added.id is not None  # noqa: S101
            for hit in similar:
                if hit.memory.id is None or hit.memory.id == added.id:
                    continue
                old = await uow.memories.find(hit.memory.id, for_update=True)
                if old is not None and old.status is MemoryStatus.ACTIVE:
                    old.supersede(added.id, now.date(), now=now, force=True)
                    await uow.memories.save(old)
                    superseded.append(hit.memory.id)
            await uow.events.append(
                "memory.memory.added",
                SUBJECT_MEMORY,
                str(added.id),
                {
                    "kind": added.kind.value,
                    "pinned": True,
                    "createdBy": cmd.created_by.value,
                    "supersededIds": [str(i) for i in superseded],
                },
            )
            await uow.commit()
        return RememberResult(memory=added, superseded_ids=tuple(superseded))


class SearchMemories:
    """语义检索记忆并按 §2.6 打分公式排序，同时累加命中记忆的访问次数。"""

    def __init__(self, *, uow: UnitOfWorkFactory, embedder: Embedder, clock: Clock) -> None:
        self._uow = uow
        self._embedder = embedder
        self._clock = clock

    async def __call__(
        self,
        query: str,
        *,
        kinds: Sequence[MemoryKind] | None = None,
        limit: int = 8,
        exclude_sensitive: bool = True,
    ) -> list[MemoryHit]:
        """检索并记录访问计数。"""
        text = query.strip()
        if not text:
            return []
        capped = max(1, min(limit, 20))
        embedding = await self._embedder.embed_query(text)
        now = self._clock.now()
        async with self._uow() as uow:
            raw = await uow.memories.find_similar(
                embedding,
                statuses=(MemoryStatus.ACTIVE,),
                limit=capped * 2,
                min_similarity=0.35,
                kinds=kinds,
                exclude_sensitive=exclude_sensitive,
            )
            scored = [
                MemoryHit(memory=item.memory, score=memory_score(item.similarity, item.memory, now))
                for item in raw
            ]
            scored.sort(key=lambda h: h.score, reverse=True)
            top = scored[:capped]
            for hit in top:
                if hit.memory.id is None:
                    continue
                current = await uow.memories.find(hit.memory.id, for_update=True)
                if current is not None:
                    current.record_access(now)
                    await uow.memories.save(current)
            await uow.commit()
        return top


class ListChangedMemories:
    """供每日小结查询今天新增或变更的记忆。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, since: datetime, until: datetime) -> list[Memory]:
        """执行。"""
        async with self._uow() as uow:
            return await uow.memories.list_changed_since(since, until)


class RevertMemoryAction:
    """供 evolution 回滚 ``memory.*`` 动作（§3.4）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, embedder: Embedder, clock: Clock) -> None:
        self._uow = uow
        self._embedder = embedder
        self._clock = clock

    async def revert(
        self,
        action: str,
        target_id: str,
        before: Mapping[str, object] | None,
        after: Mapping[str, object] | None,
    ) -> None:
        """执行对应 memory 动作的反向操作。"""
        now = self._clock.now()
        mid = int(target_id)
        if action == "memory.added":
            async with self._uow() as uow:
                mem = await uow.memories.find(mid, for_update=True)
                if mem is not None:
                    mem.retract(now=now)
                    await uow.memories.save(mem)
                    await uow.commit()
            return
        if action == "memory.updated" and before is not None:
            old_content = str(before.get("content") or "")
            old_conf = float(str(before.get("confidence") or "0.8"))
            embedding = await self._embedder.embed_document(old_content) if old_content else None
            async with self._uow() as uow:
                mem = await uow.memories.find(mid, for_update=True)
                if mem is not None and old_content:
                    mem.content = old_content
                    mem.confidence = old_conf
                    mem.updated_at = now
                    await uow.memories.save(
                        mem,
                        embedding=embedding,
                        embed_model=self._embedder.model_id if embedding is not None else None,
                    )
                    await uow.commit()
            return
        if action == "memory.superseded":
            new_id_raw = after.get("memoryId") if after else None
            async with self._uow() as uow:
                old = await uow.memories.find(mid, for_update=True)
                if old is not None:
                    old.restore_active(now=now)
                    await uow.memories.save(old)
                if new_id_raw:
                    new_mem = await uow.memories.find(int(str(new_id_raw)), for_update=True)
                    if new_mem is not None:
                        new_mem.retract(now=now)
                        await uow.memories.save(new_mem)
                await uow.commit()
            return
        if action == "memory.update_pinned" and before is not None:
            old_content = str(before.get("content") or "")
            embedding = await self._embedder.embed_document(old_content) if old_content else None
            async with self._uow() as uow:
                mem = await uow.memories.find(mid, for_update=True)
                if mem is not None and old_content:
                    mem.content = old_content
                    mem.updated_at = now
                    await uow.memories.save(
                        mem,
                        embedding=embedding,
                        embed_model=self._embedder.model_id if embedding is not None else None,
                    )
                    await uow.commit()

    async def apply_pinned_proposal(self, target_id: str, after: Mapping[str, object]) -> None:
        """用户批准修改固定记忆的提议时应用新内容。"""
        content = str(after.get("content") or "").strip()
        if not content:
            return
        embedding = await self._embedder.embed_document(content)
        now = self._clock.now()
        async with self._uow() as uow:
            mem = await uow.memories.get(int(target_id), for_update=True)
            mem.content = content
            mem.updated_at = now
            await uow.memories.save(mem, embedding=embedding, embed_model=self._embedder.model_id)
            await uow.commit()
