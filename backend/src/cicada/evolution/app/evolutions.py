"""用例：进化日志写入、查询、审批提议与一键回滚（自进化详细设计 §3.4）。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta

from ..domain.errors import (
    EvolutionRollbackConflictError,
    GuidelineLimitExceededError,
    InvalidEvolutionError,
)
from ..domain.model import (
    MAX_ACTIVE_GUIDELINES,
    SUPPRESS_DAYS,
    EvolutionEntry,
    EvolutionImportance,
    EvolutionMechanism,
    EvolutionStatus,
    GuidelineStatus,
)
from .ports import Clock, MemoryBridge, UnitOfWorkFactory


@dataclass(frozen=True)
class EvolutionPage:
    """进化日志一页。"""

    items: tuple[EvolutionEntry, ...]
    total: int
    page: int
    page_size: int


class LogEvolution:
    """供其它领域（如 memory）写入进化日志或提议（自动检查 30 天抑制键）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(
        self,
        *,
        mechanism: str,
        action: str,
        target_type: str,
        target_id: str,
        before: Mapping[str, object] | None,
        after: Mapping[str, object] | None,
        reason: str,
        evidence: Sequence[Mapping[str, str]] = (),
        status: str = "applied",
        importance: str = "minor",
        suppress_key: str | None = None,
    ) -> EvolutionEntry | None:
        """写入一条进化日志；若相同提议 30 天内曾被拒绝或回滚则跳过。"""
        now = self._clock.now()
        st = EvolutionStatus(status)
        async with self._uow() as uow:
            if st is EvolutionStatus.PROPOSED and suppress_key:
                since = now - timedelta(days=SUPPRESS_DAYS)
                if await uow.evolutions.has_recent_suppression(suppress_key, since):
                    return None
            entry = EvolutionEntry(
                id=None,
                mechanism=EvolutionMechanism(mechanism),
                action=action,
                target_type=target_type,
                target_id=target_id,
                before=dict(before) if before is not None else None,
                after=dict(after) if after is not None else None,
                reason=reason,
                evidence=[dict(e) for e in evidence],
                status=st,
                importance=EvolutionImportance(importance),
                suppress_key=suppress_key,
                created_at=now,
                applied_at=now if st is EvolutionStatus.APPLIED else None,
            )
            added = await uow.evolutions.add(entry)
            await uow.commit()
        return added


class ListEvolutions:
    """分页筛选进化日志。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(
        self,
        *,
        mechanism: EvolutionMechanism | None = None,
        importance: EvolutionImportance | None = None,
        status: EvolutionStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> EvolutionPage:
        """执行。"""
        if page < 1 or page_size < 1:
            raise InvalidEvolutionError("分页参数不正确")
        async with self._uow() as uow:
            items, total = await uow.evolutions.list_page(
                mechanism=mechanism,
                importance=importance,
                status=status,
                page=page,
                page_size=page_size,
            )
        return EvolutionPage(items=tuple(items), total=total, page=page, page_size=page_size)


class GetEvolution:
    """按 ID 读取进化日志详情。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, evolution_id: int) -> EvolutionEntry:
        """执行。"""
        async with self._uow() as uow:
            return await uow.evolutions.get(evolution_id)


class RollbackEvolution:
    """回滚一条已生效的进化日志（含同目标顺序冲突检测 + 跨领域反向执行）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, memory: MemoryBridge, clock: Clock) -> None:
        self._uow = uow
        self._memory = memory
        self._clock = clock

    async def __call__(self, evolution_id: int) -> EvolutionEntry:
        """执行回滚，返回新写入的回滚日志记录。"""
        now = self._clock.now()
        async with self._uow() as uow:
            entry = await uow.evolutions.get(evolution_id, for_update=True)
            entry.ensure_rollbackable()
            if entry.applied_at is not None:
                later = await uow.evolutions.applied_after(
                    entry.target_type, entry.target_id, entry.applied_at
                )
                blocking = [e.id for e in later if e.id is not None and e.id != entry.id]
                if blocking:
                    raise EvolutionRollbackConflictError(evolution_id, blocking)

        # 跨领域反向操作在 evolution 事务外完成（memory 有自己的 UoW），guideline 在同事务内完成。
        if entry.action.startswith("memory."):
            await self._memory.revert_memory(
                entry.action, entry.target_id, entry.before, entry.after
            )
        elif entry.action == "profile.updated":
            prev_ver = (
                int(str(entry.before.get("version")))
                if entry.before and entry.before.get("version") is not None
                else None
            )
            await self._memory.rollback_profile(prev_ver)

        async with self._uow() as uow:
            locked = await uow.evolutions.get(evolution_id, for_update=True)
            locked.ensure_rollbackable()
            if locked.action == "guideline.activated":
                g = await uow.guidelines.find(int(locked.target_id), for_update=True)
                if g is not None:
                    g.retire(now)
                    await uow.guidelines.save(g)
                if locked.before and locked.before.get("guidelineId"):
                    old = await uow.guidelines.find(
                        int(str(locked.before["guidelineId"])), for_update=True
                    )
                    if old is not None:
                        old.activate(now)
                        await uow.guidelines.save(old)
            elif locked.action == "guideline.retired":
                g = await uow.guidelines.find(int(locked.target_id), for_update=True)
                if g is not None:
                    if await uow.guidelines.count_active() >= MAX_ACTIVE_GUIDELINES:
                        raise GuidelineLimitExceededError(MAX_ACTIVE_GUIDELINES)
                    g.activate(now)
                    await uow.guidelines.save(g)

            locked.mark_rolled_back(now)
            await uow.evolutions.save(locked)
            reverse = await uow.evolutions.add(locked.reverse_entry(now))
            assert reverse.id is not None  # noqa: S101
            await uow.events.append(
                "evolution.change.rolled_back",
                "evolution",
                str(evolution_id),
                {"action": locked.action, "rollbackEvolutionId": str(reverse.id)},
            )
            await uow.commit()
        return reverse


class ApproveEvolution:
    """批准一条 ``proposed`` 提议（如固定记忆修改提议、准则提议）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, memory: MemoryBridge, clock: Clock) -> None:
        self._uow = uow
        self._memory = memory
        self._clock = clock

    async def __call__(self, evolution_id: int) -> EvolutionEntry:
        """执行批准。"""
        now = self._clock.now()
        async with self._uow() as uow:
            entry = await uow.evolutions.get(evolution_id)
            entry.ensure_proposed()

        if entry.action == "memory.update_pinned" and entry.after is not None:
            await self._memory.apply_pinned_proposal(entry.target_id, entry.after)

        async with self._uow() as uow:
            locked = await uow.evolutions.get(evolution_id, for_update=True)
            locked.ensure_proposed()
            if locked.action == "guideline.proposed":
                g = await uow.guidelines.find(int(locked.target_id), for_update=True)
                if g is not None and g.status is not GuidelineStatus.ACTIVE:
                    if await uow.guidelines.count_active() >= MAX_ACTIVE_GUIDELINES:
                        raise GuidelineLimitExceededError(MAX_ACTIVE_GUIDELINES)
                    g.activate(now)
                    await uow.guidelines.save(g)
                locked.action = "guideline.activated"
            locked.mark_applied(now)
            await uow.evolutions.save(locked)
            await uow.commit()
        return locked


class RejectEvolution:
    """拒绝一条 ``proposed`` 提议（相同 ``suppress_key`` 30 天内不再提）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, evolution_id: int) -> EvolutionEntry:
        """执行拒绝。"""
        now = self._clock.now()
        async with self._uow() as uow:
            entry = await uow.evolutions.get(evolution_id, for_update=True)
            entry.ensure_proposed()
            if entry.action == "guideline.proposed":
                g = await uow.guidelines.find(int(entry.target_id), for_update=True)
                if g is not None:
                    g.reject(now)
                    await uow.guidelines.save(g)
            entry.mark_rejected(now)
            await uow.evolutions.save(entry)
            await uow.commit()
        return entry
