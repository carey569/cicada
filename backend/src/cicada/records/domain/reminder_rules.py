"""提醒意图的处理规则（详细设计 §7.5，共用约定第 10 节第 13、14 条）。

- 置信度 ≥ 自动阈值、且记录是用户亲手输入的（文字、语音）→ 自动创建（每条记录最多 3 个）；
- 链接、文档、图片里识别出的，即使置信度高也只作为建议（防提示注入往手机上推消息）；
- 置信度在建议阈值和自动阈值之间 → 建议；更低的丢弃；
- 时间必须带时区；单次提醒还要晚于「现在 + 30 秒」，重复提醒的第一次可以在过去（reminders 从现在起
  算下一次，农历规则的日期也由它算）；已经创建过的（指纹相同）跳过。
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .model import RecordKind, ReminderIntent, ReminderSuggestion

AUTO_REMINDER_KINDS: frozenset[RecordKind] = frozenset({RecordKind.TEXT, RecordKind.AUDIO})
"""只有这两类记录能自动创建提醒。"""

REASON_EXTERNAL = "来自网页、文档或图片的内容，需要你确认"
REASON_TOO_MANY = "超过每条记录自动创建提醒的数量上限"


@dataclass(frozen=True)
class ReminderPolicy:
    """阈值（可配置，``CICADA_RECORDS_REMINDER_*``）。"""

    auto_confidence: float = 0.8
    suggest_confidence: float = 0.5
    max_auto: int = 3
    min_lead: timedelta = timedelta(seconds=30)


@dataclass(frozen=True)
class ReminderPlan:
    """一条记录的提醒意图分成两组：要自动创建的、只作为建议的。"""

    to_create: list[ReminderIntent] = field(default_factory=list)
    suggestions: list[ReminderSuggestion] = field(default_factory=list)


def clamp_confidence(value: float) -> float:
    """置信度截到 [0, 1]。"""
    return min(max(value, 0.0), 1.0)


def plan_reminders(
    kind: RecordKind,
    intents: Iterable[ReminderIntent],
    *,
    now: datetime,
    policy: ReminderPolicy,
    already_created: Iterable[str] = (),
) -> ReminderPlan:
    """按置信度、记录类型、时间和数量上限把意图分组。"""
    created = set(already_created)
    plan = ReminderPlan()
    seen: set[str] = set()
    earliest = now + policy.min_lead
    for raw in intents:
        if raw.fire_at.utcoffset() is None or (not raw.rrule and raw.fire_at < earliest):
            continue
        intent = ReminderIntent(
            title=raw.title.strip(),
            fire_at=raw.fire_at,
            rrule=raw.rrule or None,
            note=raw.note.strip(),
            confidence=clamp_confidence(raw.confidence),
            evidence=raw.evidence.strip(),
            advance=raw.advance,
        )
        if not intent.title or intent.confidence < policy.suggest_confidence:
            continue
        fingerprint = intent.fingerprint()
        if fingerprint in seen or fingerprint in created:
            continue
        seen.add(fingerprint)
        if intent.confidence < policy.auto_confidence:
            plan.suggestions.append(ReminderSuggestion.from_intent(intent))
        elif kind not in AUTO_REMINDER_KINDS:
            plan.suggestions.append(ReminderSuggestion.from_intent(intent, REASON_EXTERNAL))
        elif len(plan.to_create) + len(created) >= policy.max_auto:
            plan.suggestions.append(ReminderSuggestion.from_intent(intent, REASON_TOO_MANY))
        else:
            plan.to_create.append(intent)
    return plan
