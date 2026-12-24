"""evolution 接口 Pydantic 请求 / 响应模型（camelCase，ID 为字符串）。"""

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from cicada.evolution.domain.model import (
    EvolutionEntry,
    Guideline,
    Reflection,
)
from cicada.platform.api import ApiModel

type FeedbackTargetLiteral = Literal[
    "message",
    "record",
    "reminder",
    "memory",
    "profile",
    "guideline",
    "skill",
    "skill_run",
    "reflection",
]
type GuidelineScopeLiteral = Literal[
    "global", "chat", "capture", "reminder", "reflection", "decision"
]
type GuidelineStatusLiteral = Literal["proposed", "active", "retired", "rejected"]
type EvolutionMechanismLiteral = Literal[
    "memory", "profile", "guideline", "param", "reflection", "skill"
]
type EvolutionImportanceLiteral = Literal["minor", "major"]
type EvolutionStatusLiteral = Literal["proposed", "applied", "rejected", "rolled_back"]
type ReflectionPeriodLiteral = Literal["daily", "weekly", "monthly"]


class CreateFeedbackIn(ApiModel):
    """提交 👍 / 👎 反馈。"""

    target_type: FeedbackTargetLiteral = "message"
    target_id: str = Field(min_length=1, max_length=100)
    kind: Literal["thumb"] = "thumb"
    value: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=500)


class CreateFeedbackOut(ApiModel):
    """提交反馈响应。"""

    feedback_id: str


class CreateGuidelineIn(ApiModel):
    """手动新建一条行为准则。"""

    scope: GuidelineScopeLiteral = "chat"
    content: str = Field(min_length=1, max_length=300)


class UpdateGuidelineIn(ApiModel):
    """编辑准则或切换状态。"""

    content: str | None = Field(default=None, min_length=1, max_length=300)
    scope: GuidelineScopeLiteral | None = None
    status: GuidelineStatusLiteral | None = None


class GuidelineOut(ApiModel):
    """一条行为准则。"""

    id: str
    scope: str
    content: str
    source: str
    status: str
    supersedes_id: str | None
    evidence: list[dict[str, str]]
    created_at: datetime | None
    activated_at: datetime | None
    retired_at: datetime | None

    @classmethod
    def from_domain(cls, g: Guideline) -> "GuidelineOut":
        """领域 → DTO。"""
        return cls(
            id=str(g.id or 0),
            scope=g.scope.value,
            content=g.content,
            source=g.source.value,
            status=g.status.value,
            supersedes_id=str(g.supersedes_id) if g.supersedes_id is not None else None,
            evidence=g.evidence,
            created_at=g.created_at,
            activated_at=g.activated_at,
            retired_at=g.retired_at,
        )


class EvolutionOut(ApiModel):
    """一条进化日志或提议。"""

    id: str
    mechanism: str
    action: str
    target_type: str
    target_id: str
    status: str
    importance: str
    summary: str
    reason: str
    evidence: list[dict[str, str]]
    before: dict[str, object] | None
    after: dict[str, object] | None
    rollback_of: str | None
    created_at: datetime | None
    applied_at: datetime | None
    resolved_at: datetime | None
    rollbackable: bool

    @classmethod
    def from_domain(cls, entry: EvolutionEntry) -> "EvolutionOut":
        """领域 → DTO。"""
        return cls(
            id=str(entry.id or 0),
            mechanism=entry.mechanism.value,
            action=entry.action,
            target_type=entry.target_type,
            target_id=entry.target_id,
            status=entry.status.value,
            importance=entry.importance.value,
            summary=entry.summary(),
            reason=entry.reason,
            evidence=entry.evidence,
            before=entry.before,
            after=entry.after,
            rollback_of=str(entry.rollback_of) if entry.rollback_of is not None else None,
            created_at=entry.created_at,
            applied_at=entry.applied_at,
            resolved_at=entry.resolved_at,
            rollbackable=entry.rollbackable,
        )


class RollbackEvolutionOut(ApiModel):
    """回滚结果。"""

    rollback_evolution_id: str


class ReflectionOut(ApiModel):
    """一篇每日小结 / 回顾。"""

    id: str
    period: str
    period_start: date
    period_end: date
    content_md: str
    highlights: dict[str, object]
    record_id: str | None
    notified: bool
    created_at: datetime

    @classmethod
    def from_domain(cls, r: Reflection) -> "ReflectionOut":
        """领域 → DTO。"""
        return cls(
            id=str(r.id or 0),
            period=r.period.value,
            period_start=r.period_start,
            period_end=r.period_end,
            content_md=r.content_md,
            highlights=r.highlights,
            record_id=str(r.record_id) if r.record_id is not None else None,
            notified=r.notified,
            created_at=r.created_at,
        )


class ReflectionSettingsOut(ApiModel):
    """反思推送配置。"""

    daily_notify: bool


class UpdateReflectionSettingsIn(ApiModel):
    """修改反思推送配置。"""

    daily_notify: bool
