"""用例：行为准则的查询、新增（含冲突/重复检测与 30 条上限）和修改（自进化详细设计 §3.2）。"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from ..domain.errors import GuidelineLimitExceededError
from ..domain.model import (
    MAX_ACTIVE_GUIDELINES,
    EvolutionEntry,
    EvolutionImportance,
    EvolutionMechanism,
    EvolutionStatus,
    Guideline,
    GuidelineScope,
    GuidelineSource,
    GuidelineStatus,
)
from .ports import Clock, GuidelineConflictChecker, UnitOfWorkFactory


def _guideline_snapshot(g: Guideline) -> dict[str, object]:
    return {
        "guidelineId": str(g.id or ""),
        "scope": g.scope.value,
        "content": g.content,
        "status": g.status.value,
    }


def _guideline_suppress_key(scope: GuidelineScope, content: str) -> str:
    digest = hashlib.sha256(f"{scope.value}:{content}".encode()).hexdigest()[:16]
    return f"guideline:{scope.value}:{digest}"


@dataclass(frozen=True)
class CreateGuidelineCommand:
    """新建一条准则（生效或待确认提议）。"""

    scope: GuidelineScope
    content: str
    source: GuidelineSource = GuidelineSource.MANUAL
    active: bool = True
    reason: str = "用户手动添加准则"
    evidence: list[dict[str, str]] | None = None
    skip_conflict_check: bool = False


@dataclass(frozen=True)
class UpdateGuidelineCommand:
    """编辑或切换准则状态。"""

    guideline_id: int
    content: str | None = None
    scope: GuidelineScope | None = None
    status: GuidelineStatus | None = None


class ListGuidelines:
    """按状态列出准则。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, status: GuidelineStatus | None = None) -> list[Guideline]:
        """执行。"""
        async with self._uow() as uow:
            return await uow.guidelines.list_by_status(status)


class ListActiveGuidelines:
    """供 assistant / records / reflection 读取指定范围的生效准则文本。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, scopes: Sequence[str]) -> list[str]:
        """按 ``activated_at`` 顺序返回生效准则内容列表。"""
        parsed: list[GuidelineScope] = []
        for s in scopes:
            try:
                parsed.append(GuidelineScope(s))
            except ValueError:
                continue
        if not parsed:
            return []
        async with self._uow() as uow:
            items = await uow.guidelines.list_active_by_scopes(parsed)
        return [g.content for g in items]


class CreateGuideline:
    """新增准则：先检查重复 / 冲突，再落库并写进化日志（超过 30 条抛 ``GuidelineLimitExceededError``）。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        checker: GuidelineConflictChecker | None,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._checker = checker
        self._clock = clock

    async def __call__(self, cmd: CreateGuidelineCommand) -> Guideline | None:
        """执行；若与已有准则重复则返回 None。"""
        now = self._clock.now()
        cleaned = " ".join(cmd.content.split())

        async with self._uow() as uow:
            existing = await uow.guidelines.list_active_by_scopes((cmd.scope,))

        supersedes_id: int | None = None
        if not cmd.skip_conflict_check and existing:
            if any(g.content == cleaned for g in existing):
                return None
            if self._checker is not None:
                check = await self._checker.check(
                    scope=cmd.scope, content=cleaned, existing=existing
                )
                if check.status == "duplicate":
                    return None
                if check.status == "conflict" and check.target_id is not None:
                    supersedes_id = check.target_id

        async with self._uow() as uow:
            if cmd.active:
                active_count = await uow.guidelines.count_active()
                effective_delta = 0 if supersedes_id is not None else 1
                if active_count + effective_delta > MAX_ACTIVE_GUIDELINES:
                    raise GuidelineLimitExceededError(MAX_ACTIVE_GUIDELINES)

            superseded_snapshot: dict[str, object] | None = None
            if cmd.active and supersedes_id is not None:
                old = await uow.guidelines.find(supersedes_id, for_update=True)
                if old is not None and old.status is GuidelineStatus.ACTIVE:
                    superseded_snapshot = _guideline_snapshot(old)
                    old.retire(now)
                    await uow.guidelines.save(old)

            guideline = Guideline.create(
                scope=cmd.scope,
                content=cleaned,
                source=cmd.source,
                active=cmd.active,
                supersedes_id=supersedes_id,
                evidence=cmd.evidence,
                now=now,
            )
            added = await uow.guidelines.add(guideline)
            assert added.id is not None  # noqa: S101

            action = "guideline.activated" if cmd.active else "guideline.proposed"
            status_val = EvolutionStatus.APPLIED if cmd.active else EvolutionStatus.PROPOSED
            await uow.evolutions.add(
                EvolutionEntry(
                    id=None,
                    mechanism=EvolutionMechanism.GUIDELINE,
                    action=action,
                    target_type="guideline",
                    target_id=str(added.id),
                    before=superseded_snapshot,
                    after=_guideline_snapshot(added),
                    reason=cmd.reason,
                    evidence=list(cmd.evidence or ()),
                    status=status_val,
                    importance=EvolutionImportance.MAJOR,
                    suppress_key=_guideline_suppress_key(added.scope, added.content),
                    created_at=now,
                    applied_at=now if cmd.active else None,
                )
            )
            event_type = (
                "evolution.guideline.activated" if cmd.active else "evolution.guideline.proposed"
            )
            await uow.events.append(
                event_type,
                "guideline",
                str(added.id),
                {"scope": added.scope.value, "source": added.source.value},
            )
            await uow.commit()
        return added


class UpdateGuideline:
    """修改准则内容 / 范围或切换状态（启用 / 停用 / 拒绝）并记进化日志。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: UpdateGuidelineCommand) -> Guideline:
        """执行。"""
        now = self._clock.now()
        async with self._uow() as uow:
            g = await uow.guidelines.get(cmd.guideline_id, for_update=True)
            before = _guideline_snapshot(g)
            old_status = g.status
            if cmd.content is not None:
                g.update_content(cmd.content)
            if cmd.scope is not None:
                g.scope = cmd.scope
            if cmd.status is not None and cmd.status is not old_status:
                if cmd.status is GuidelineStatus.ACTIVE:
                    if await uow.guidelines.count_active() >= MAX_ACTIVE_GUIDELINES:
                        raise GuidelineLimitExceededError(MAX_ACTIVE_GUIDELINES)
                    g.activate(now)
                elif cmd.status is GuidelineStatus.RETIRED:
                    g.retire(now)
                elif cmd.status is GuidelineStatus.REJECTED:
                    g.reject(now)
            await uow.guidelines.save(g)

            if cmd.status is not None and cmd.status is not old_status:
                if cmd.status is GuidelineStatus.ACTIVE:
                    await uow.evolutions.add(
                        EvolutionEntry(
                            id=None,
                            mechanism=EvolutionMechanism.GUIDELINE,
                            action="guideline.activated",
                            target_type="guideline",
                            target_id=str(cmd.guideline_id),
                            before=None,
                            after=_guideline_snapshot(g),
                            reason="用户启用准则",
                            evidence=[],
                            status=EvolutionStatus.APPLIED,
                            importance=EvolutionImportance.MAJOR,
                            created_at=now,
                            applied_at=now,
                        )
                    )
                    await uow.events.append(
                        "evolution.guideline.activated",
                        "guideline",
                        str(cmd.guideline_id),
                        {"scope": g.scope.value},
                    )
                elif cmd.status is GuidelineStatus.RETIRED:
                    await uow.evolutions.add(
                        EvolutionEntry(
                            id=None,
                            mechanism=EvolutionMechanism.GUIDELINE,
                            action="guideline.retired",
                            target_type="guideline",
                            target_id=str(cmd.guideline_id),
                            before=before,
                            after=None,
                            reason="用户停用准则",
                            evidence=[],
                            status=EvolutionStatus.APPLIED,
                            importance=EvolutionImportance.MAJOR,
                            created_at=now,
                            applied_at=now,
                        )
                    )
                    await uow.events.append(
                        "evolution.guideline.retired",
                        "guideline",
                        str(cmd.guideline_id),
                        {"scope": g.scope.value},
                    )
            await uow.commit()
        return g
