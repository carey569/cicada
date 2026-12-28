"""evolution 仓储实现（feedback / guidelines / evolutions / reflections）。"""

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.evolution.domain.errors import (
    EvolutionNotFoundError,
    GuidelineNotFoundError,
    ReflectionNotFoundError,
)
from cicada.evolution.domain.model import (
    EvolutionEntry,
    EvolutionImportance,
    EvolutionMechanism,
    EvolutionStatus,
    Feedback,
    FeedbackDetector,
    FeedbackKind,
    FeedbackSignal,
    FeedbackTargetType,
    Guideline,
    GuidelineScope,
    GuidelineSource,
    GuidelineStatus,
    Reflection,
    ReflectionPeriod,
)


def _dict_or_none(raw: object) -> dict[str, object] | None:
    return dict(raw) if isinstance(raw, dict) else None


def _evidence_list(raw: object) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, dict):
            out.append({str(k): str(v) for k, v in item.items()})
    return out


def _row_to_feedback(row: RowMapping) -> Feedback:
    return Feedback(
        id=int(row["id"]),
        target_type=FeedbackTargetType(str(row["target_type"])),
        target_id=str(row["target_id"]),
        kind=FeedbackKind(str(row["kind"])),
        value=int(row["value"]) if row["value"] is not None else None,
        comment=row["comment"],
        signal=FeedbackSignal(str(row["signal"])),
        detected_by=FeedbackDetector(str(row["detected_by"])),
        context=dict(row["context"]) if isinstance(row["context"], dict) else {},
        handled_at=row["handled_at"],
        created_at=row["created_at"],
    )


def _row_to_guideline(row: RowMapping) -> Guideline:
    return Guideline(
        id=int(row["id"]),
        scope=GuidelineScope(str(row["scope"])),
        content=str(row["content"]),
        source=GuidelineSource(str(row["source"])),
        status=GuidelineStatus(str(row["status"])),
        supersedes_id=int(row["supersedes_id"]) if row["supersedes_id"] is not None else None,
        evidence=_evidence_list(row["evidence"]),
        created_at=row["created_at"],
        activated_at=row["activated_at"],
        retired_at=row["retired_at"],
    )


def _row_to_evolution(row: RowMapping) -> EvolutionEntry:
    return EvolutionEntry(
        id=int(row["id"]),
        mechanism=EvolutionMechanism(str(row["mechanism"])),
        action=str(row["action"]),
        target_type=str(row["target_type"]),
        target_id=str(row["target_id"]),
        before=_dict_or_none(row["before"]),
        after=_dict_or_none(row["after"]),
        reason=str(row["reason"]),
        evidence=_evidence_list(row["evidence"]),
        status=EvolutionStatus(str(row["status"])),
        importance=EvolutionImportance(str(row["importance"])),
        rollback_of=int(row["rollback_of"]) if row["rollback_of"] is not None else None,
        suppress_key=row["suppress_key"],
        created_at=row["created_at"],
        applied_at=row["applied_at"],
        resolved_at=row["resolved_at"],
    )


def _row_to_reflection(row: RowMapping) -> Reflection:
    return Reflection(
        id=int(row["id"]),
        period=ReflectionPeriod(str(row["period"])),
        period_start=row["period_start"],
        period_end=row["period_end"],
        content_md=str(row["content_md"]),
        highlights=dict(row["highlights"]) if isinstance(row["highlights"], dict) else {},
        record_id=int(row["record_id"]) if row["record_id"] is not None else None,
        notified=bool(row["notified"]),
        created_at=row["created_at"],
    )


_SQL_INSERT_FEEDBACK = text(
    "INSERT INTO feedback "
    "(target_type, target_id, kind, value, comment, signal, detected_by, context, handled_at, created_at) "
    "VALUES (:target_type, :target_id, :kind, :value, :comment, :signal, :detected_by, "
    "CAST(:context AS jsonb), :handled_at, COALESCE(CAST(:created_at AS timestamptz), now())) "
    "RETURNING id, target_type, target_id, kind, value, comment, signal, detected_by, "
    "context, handled_at, created_at"
)
_SQL_ALL_FEEDBACK = text(
    "SELECT id, target_type, target_id, kind, value, comment, signal, detected_by, "
    "context, handled_at, created_at FROM feedback ORDER BY id"
)

_SQL_INSERT_GUIDELINE = text(
    "INSERT INTO guidelines "
    "(scope, content, source, status, supersedes_id, evidence, created_at, activated_at, retired_at) "
    "VALUES (:scope, :content, :source, :status, :supersedes_id, CAST(:evidence AS jsonb), "
    "COALESCE(CAST(:created_at AS timestamptz), now()), :activated_at, :retired_at) "
    "RETURNING id, scope, content, source, status, supersedes_id, evidence, "
    "created_at, activated_at, retired_at"
)
_SQL_GET_GUIDELINE = text(
    "SELECT id, scope, content, source, status, supersedes_id, evidence, "
    "created_at, activated_at, retired_at FROM guidelines WHERE id = :id"
)
_SQL_GET_GUIDELINE_LOCK = text(
    "SELECT id, scope, content, source, status, supersedes_id, evidence, "
    "created_at, activated_at, retired_at FROM guidelines WHERE id = :id FOR UPDATE"
)
_SQL_UPDATE_GUIDELINE = text(
    "UPDATE guidelines SET scope = :scope, content = :content, status = :status, "
    "supersedes_id = :supersedes_id, evidence = CAST(:evidence AS jsonb), "
    "activated_at = :activated_at, retired_at = :retired_at WHERE id = :id"
)
_SQL_LIST_GUIDELINES = text(
    "SELECT id, scope, content, source, status, supersedes_id, evidence, "
    "created_at, activated_at, retired_at FROM guidelines "
    "WHERE (CAST(:status AS text) IS NULL OR status = CAST(:status AS text)) "
    "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'proposed' THEN 1 ELSE 2 END, "
    "COALESCE(activated_at, created_at) DESC, id DESC"
)
_SQL_ACTIVE_GUIDELINES_SCOPES = text(
    "SELECT id, scope, content, source, status, supersedes_id, evidence, "
    "created_at, activated_at, retired_at FROM guidelines "
    "WHERE status = 'active' AND scope = ANY(CAST(:scopes AS text[])) "
    "ORDER BY COALESCE(activated_at, created_at) ASC, id ASC"
)
_SQL_COUNT_ACTIVE_GUIDELINES = text("SELECT count(*) FROM guidelines WHERE status = 'active'")

_SQL_INSERT_EVOLUTION = text(
    "INSERT INTO evolutions "
    "(mechanism, action, target_type, target_id, before, after, reason, evidence, status, "
    "importance, rollback_of, suppress_key, created_at, applied_at, resolved_at) "
    "VALUES (:mechanism, :action, :target_type, :target_id, CAST(:before AS jsonb), "
    "CAST(:after AS jsonb), :reason, CAST(:evidence AS jsonb), :status, :importance, "
    ":rollback_of, :suppress_key, COALESCE(CAST(:created_at AS timestamptz), now()), "
    ":applied_at, :resolved_at) "
    "RETURNING id, mechanism, action, target_type, target_id, before, after, reason, evidence, "
    "status, importance, rollback_of, suppress_key, created_at, applied_at, resolved_at"
)
_SQL_GET_EVOLUTION = text(
    "SELECT id, mechanism, action, target_type, target_id, before, after, reason, evidence, "
    "status, importance, rollback_of, suppress_key, created_at, applied_at, resolved_at "
    "FROM evolutions WHERE id = :id"
)
_SQL_GET_EVOLUTION_LOCK = text(
    "SELECT id, mechanism, action, target_type, target_id, before, after, reason, evidence, "
    "status, importance, rollback_of, suppress_key, created_at, applied_at, resolved_at "
    "FROM evolutions WHERE id = :id FOR UPDATE"
)
_SQL_UPDATE_EVOLUTION = text(
    "UPDATE evolutions SET action = :action, status = :status, applied_at = :applied_at, "
    "resolved_at = :resolved_at WHERE id = :id"
)
_SQL_COUNT_EVOLUTIONS = text(
    "SELECT count(*) FROM evolutions "
    "WHERE (CAST(:mechanism AS text) IS NULL OR mechanism = CAST(:mechanism AS text)) "
    "AND (CAST(:importance AS text) IS NULL OR importance = CAST(:importance AS text)) "
    "AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))"
)
_SQL_PAGE_EVOLUTIONS = text(
    "SELECT id, mechanism, action, target_type, target_id, before, after, reason, evidence, "
    "status, importance, rollback_of, suppress_key, created_at, applied_at, resolved_at "
    "FROM evolutions "
    "WHERE (CAST(:mechanism AS text) IS NULL OR mechanism = CAST(:mechanism AS text)) "
    "AND (CAST(:importance AS text) IS NULL OR importance = CAST(:importance AS text)) "
    "AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text)) "
    "ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset"
)
_SQL_APPLIED_AFTER = text(
    "SELECT id, mechanism, action, target_type, target_id, before, after, reason, evidence, "
    "status, importance, rollback_of, suppress_key, created_at, applied_at, resolved_at "
    "FROM evolutions "
    "WHERE target_type = :target_type AND target_id = :target_id "
    "AND status = 'applied' AND rollback_of IS NULL AND applied_at > :after "
    "ORDER BY applied_at DESC, id DESC"
)
_SQL_HAS_SUPPRESSION = text(
    "SELECT 1 FROM evolutions "
    "WHERE suppress_key = :key AND status IN ('rejected', 'rolled_back') "
    "AND COALESCE(resolved_at, created_at) >= :since LIMIT 1"
)
_SQL_ALL_EVOLUTIONS = text(
    "SELECT id, mechanism, action, target_type, target_id, before, after, reason, evidence, "
    "status, importance, rollback_of, suppress_key, created_at, applied_at, resolved_at "
    "FROM evolutions ORDER BY id"
)

_SQL_UPSERT_REFLECTION = text(
    "INSERT INTO reflections "
    "(period, period_start, period_end, content_md, highlights, record_id, notified, created_at) "
    "VALUES (:period, :period_start, :period_end, :content_md, CAST(:highlights AS jsonb), "
    ":record_id, :notified, COALESCE(CAST(:created_at AS timestamptz), now())) "
    "ON CONFLICT (period, period_start) DO UPDATE SET "
    "period_end = EXCLUDED.period_end, content_md = EXCLUDED.content_md, "
    "highlights = EXCLUDED.highlights, record_id = COALESCE(EXCLUDED.record_id, reflections.record_id), "
    "notified = EXCLUDED.notified "
    "RETURNING id, period, period_start, period_end, content_md, highlights, record_id, "
    "notified, created_at"
)
_SQL_GET_REFLECTION = text(
    "SELECT id, period, period_start, period_end, content_md, highlights, record_id, "
    "notified, created_at FROM reflections WHERE id = :id"
)
_SQL_COUNT_REFLECTIONS = text(
    "SELECT count(*) FROM reflections "
    "WHERE (CAST(:period AS text) IS NULL OR period = CAST(:period AS text))"
)
_SQL_PAGE_REFLECTIONS = text(
    "SELECT id, period, period_start, period_end, content_md, highlights, record_id, "
    "notified, created_at FROM reflections "
    "WHERE (CAST(:period AS text) IS NULL OR period = CAST(:period AS text)) "
    "ORDER BY period_start DESC, id DESC LIMIT :limit OFFSET :offset"
)
_SQL_ALL_REFLECTIONS = text(
    "SELECT id, period, period_start, period_end, content_md, highlights, record_id, "
    "notified, created_at FROM reflections ORDER BY period_start DESC, id DESC"
)


class SqlFeedbackRepository:
    """``feedback`` 仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, feedback: Feedback) -> Feedback:
        """插入反馈。"""
        row = (
            (
                await self._session.execute(
                    _SQL_INSERT_FEEDBACK,
                    {
                        "target_type": feedback.target_type.value,
                        "target_id": feedback.target_id,
                        "kind": feedback.kind.value,
                        "value": feedback.value,
                        "comment": feedback.comment,
                        "signal": feedback.signal.value,
                        "detected_by": feedback.detected_by.value,
                        "context": json.dumps(dict(feedback.context), ensure_ascii=False),
                        "handled_at": feedback.handled_at,
                        "created_at": feedback.created_at,
                    },
                )
            )
            .mappings()
            .one()
        )
        return _row_to_feedback(row)

    async def list_all(self) -> list[Feedback]:
        """导出全部反馈。"""
        rows = (await self._session.execute(_SQL_ALL_FEEDBACK)).mappings().all()
        return [_row_to_feedback(r) for r in rows]


class SqlGuidelineRepository:
    """``guidelines`` 仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, guideline: Guideline) -> Guideline:
        """插入准则。"""
        row = (
            (
                await self._session.execute(
                    _SQL_INSERT_GUIDELINE,
                    {
                        "scope": guideline.scope.value,
                        "content": guideline.content,
                        "source": guideline.source.value,
                        "status": guideline.status.value,
                        "supersedes_id": guideline.supersedes_id,
                        "evidence": json.dumps(guideline.evidence, ensure_ascii=False),
                        "created_at": guideline.created_at,
                        "activated_at": guideline.activated_at,
                        "retired_at": guideline.retired_at,
                    },
                )
            )
            .mappings()
            .one()
        )
        return _row_to_guideline(row)

    async def find(self, guideline_id: int, *, for_update: bool = False) -> Guideline | None:
        """按 ID 查。"""
        stmt = _SQL_GET_GUIDELINE_LOCK if for_update else _SQL_GET_GUIDELINE
        row = (await self._session.execute(stmt, {"id": guideline_id})).mappings().one_or_none()
        return None if row is None else _row_to_guideline(row)

    async def get(self, guideline_id: int, *, for_update: bool = False) -> Guideline:
        """按 ID 查；不存在抛 ``GuidelineNotFoundError``。"""
        found = await self.find(guideline_id, for_update=for_update)
        if found is None:
            raise GuidelineNotFoundError(guideline_id)
        return found

    async def save(self, guideline: Guideline) -> None:
        """更新准则。"""
        assert guideline.id is not None  # noqa: S101
        await self._session.execute(
            _SQL_UPDATE_GUIDELINE,
            {
                "id": guideline.id,
                "scope": guideline.scope.value,
                "content": guideline.content,
                "status": guideline.status.value,
                "supersedes_id": guideline.supersedes_id,
                "evidence": json.dumps(guideline.evidence, ensure_ascii=False),
                "activated_at": guideline.activated_at,
                "retired_at": guideline.retired_at,
            },
        )

    async def list_by_status(self, status: GuidelineStatus | None = None) -> list[Guideline]:
        """按状态列出准则。"""
        rows = (
            (
                await self._session.execute(
                    _SQL_LIST_GUIDELINES, {"status": status.value if status is not None else None}
                )
            )
            .mappings()
            .all()
        )
        return [_row_to_guideline(r) for r in rows]

    async def list_active_by_scopes(self, scopes: Sequence[GuidelineScope]) -> list[Guideline]:
        """按范围列出全部生效准则。"""
        rows = (
            (
                await self._session.execute(
                    _SQL_ACTIVE_GUIDELINES_SCOPES, {"scopes": [s.value for s in scopes]}
                )
            )
            .mappings()
            .all()
        )
        return [_row_to_guideline(r) for r in rows]

    async def count_active(self) -> int:
        """当前生效准则数。"""
        return int((await self._session.execute(_SQL_COUNT_ACTIVE_GUIDELINES)).scalar_one())


class SqlEvolutionRepository:
    """``evolutions`` 仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: EvolutionEntry) -> EvolutionEntry:
        """插入进化日志。"""
        row = (
            (
                await self._session.execute(
                    _SQL_INSERT_EVOLUTION,
                    {
                        "mechanism": entry.mechanism.value,
                        "action": entry.action,
                        "target_type": entry.target_type,
                        "target_id": entry.target_id,
                        "before": (
                            json.dumps(entry.before, ensure_ascii=False)
                            if entry.before is not None
                            else None
                        ),
                        "after": (
                            json.dumps(entry.after, ensure_ascii=False)
                            if entry.after is not None
                            else None
                        ),
                        "reason": entry.reason,
                        "evidence": json.dumps(entry.evidence, ensure_ascii=False),
                        "status": entry.status.value,
                        "importance": entry.importance.value,
                        "rollback_of": entry.rollback_of,
                        "suppress_key": entry.suppress_key,
                        "created_at": entry.created_at,
                        "applied_at": entry.applied_at,
                        "resolved_at": entry.resolved_at,
                    },
                )
            )
            .mappings()
            .one()
        )
        return _row_to_evolution(row)

    async def get(self, evolution_id: int, *, for_update: bool = False) -> EvolutionEntry:
        """按 ID 查；不存在抛 ``EvolutionNotFoundError``。"""
        stmt = _SQL_GET_EVOLUTION_LOCK if for_update else _SQL_GET_EVOLUTION
        row = (await self._session.execute(stmt, {"id": evolution_id})).mappings().one_or_none()
        if row is None:
            raise EvolutionNotFoundError(evolution_id)
        return _row_to_evolution(row)

    async def save(self, entry: EvolutionEntry) -> None:
        """更新状态与时间字段。"""
        assert entry.id is not None  # noqa: S101
        await self._session.execute(
            _SQL_UPDATE_EVOLUTION,
            {
                "id": entry.id,
                "action": entry.action,
                "status": entry.status.value,
                "applied_at": entry.applied_at,
                "resolved_at": entry.resolved_at,
            },
        )

    async def list_page(
        self,
        *,
        mechanism: EvolutionMechanism | None = None,
        importance: EvolutionImportance | None = None,
        status: EvolutionStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvolutionEntry], int]:
        """分页列出进化日志。"""
        params: dict[str, Any] = {
            "mechanism": mechanism.value if mechanism is not None else None,
            "importance": importance.value if importance is not None else None,
            "status": status.value if status is not None else None,
            "limit": page_size,
            "offset": (page - 1) * page_size,
        }
        total = int((await self._session.execute(_SQL_COUNT_EVOLUTIONS, params)).scalar_one())
        rows = (await self._session.execute(_SQL_PAGE_EVOLUTIONS, params)).mappings().all()
        return [_row_to_evolution(r) for r in rows], total

    async def applied_after(
        self, target_type: str, target_id: str, after: datetime
    ) -> list[EvolutionEntry]:
        """查同一目标在 ``after`` 之后仍生效的变更。"""
        rows = (
            (
                await self._session.execute(
                    _SQL_APPLIED_AFTER,
                    {"target_type": target_type, "target_id": target_id, "after": after},
                )
            )
            .mappings()
            .all()
        )
        return [_row_to_evolution(r) for r in rows]

    async def has_recent_suppression(self, suppress_key: str, since: datetime) -> bool:
        """近 30 天内是否有拒绝或回滚记录。"""
        found = (
            await self._session.execute(_SQL_HAS_SUPPRESSION, {"key": suppress_key, "since": since})
        ).scalar_one_or_none()
        return found is not None

    async def list_all(self) -> list[EvolutionEntry]:
        """导出全部进化日志。"""
        rows = (await self._session.execute(_SQL_ALL_EVOLUTIONS)).mappings().all()
        return [_row_to_evolution(r) for r in rows]


class SqlReflectionRepository:
    """``reflections`` 仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, reflection: Reflection) -> Reflection:
        """按 ``(period, period_start)`` 写入或更新。"""
        row = (
            (
                await self._session.execute(
                    _SQL_UPSERT_REFLECTION,
                    {
                        "period": reflection.period.value,
                        "period_start": reflection.period_start,
                        "period_end": reflection.period_end,
                        "content_md": reflection.content_md,
                        "highlights": json.dumps(reflection.highlights, ensure_ascii=False),
                        "record_id": reflection.record_id,
                        "notified": reflection.notified,
                        "created_at": reflection.created_at,
                    },
                )
            )
            .mappings()
            .one()
        )
        return _row_to_reflection(row)

    async def get(self, reflection_id: int) -> Reflection:
        """按 ID 查；不存在抛 ``ReflectionNotFoundError``。"""
        row = (
            (await self._session.execute(_SQL_GET_REFLECTION, {"id": reflection_id}))
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ReflectionNotFoundError(reflection_id)
        return _row_to_reflection(row)

    async def list_page(
        self, *, period: ReflectionPeriod | None = None, page: int = 1, page_size: int = 20
    ) -> tuple[list[Reflection], int]:
        """分页列出回顾。"""
        params: dict[str, Any] = {
            "period": period.value if period is not None else None,
            "limit": page_size,
            "offset": (page - 1) * page_size,
        }
        total = int((await self._session.execute(_SQL_COUNT_REFLECTIONS, params)).scalar_one())
        rows = (await self._session.execute(_SQL_PAGE_REFLECTIONS, params)).mappings().all()
        return [_row_to_reflection(r) for r in rows], total

    async def list_all(self) -> list[Reflection]:
        """导出全部回顾。"""
        rows = (await self._session.execute(_SQL_ALL_REFLECTIONS)).mappings().all()
        return [_row_to_reflection(r) for r in rows]
