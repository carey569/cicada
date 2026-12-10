"""提醒意图规则：三档置信度、只有文字和语音能自动创建、最多 3 个、指纹去重、时间校验。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.records.domain.model import RecordKind, ReminderIntent
from cicada.records.domain.reminder_rules import (
    REASON_EXTERNAL,
    REASON_TOO_MANY,
    ReminderPolicy,
    plan_reminders,
)

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
POLICY = ReminderPolicy()


def intent(
    title: str = "交周报", *, confidence: float = 0.9, at: datetime | None = None
) -> ReminderIntent:
    return ReminderIntent(
        title, at or NOW + timedelta(days=1), None, " 备注 ", confidence, " 证据 "
    )


@pytest.mark.parametrize(
    ("confidence", "created", "suggested"),
    [(0.95, 1, 0), (0.8, 1, 0), (0.79, 0, 1), (0.5, 0, 1), (0.49, 0, 0), (1.5, 1, 0), (-1, 0, 0)],
)
def test_three_confidence_tiers(confidence: float, created: int, suggested: int) -> None:
    plan = plan_reminders(RecordKind.TEXT, [intent(confidence=confidence)], now=NOW, policy=POLICY)
    assert len(plan.to_create) == created
    assert len(plan.suggestions) == suggested
    for item in plan.to_create:
        assert 0 <= item.confidence <= 1
        assert item.note == "备注"
    for suggestion in plan.suggestions:
        assert suggestion.reason is None


@pytest.mark.parametrize("kind", [RecordKind.TEXT, RecordKind.AUDIO])
def test_text_and_audio_create_automatically(kind: RecordKind) -> None:
    plan = plan_reminders(kind, [intent()], now=NOW, policy=POLICY)
    assert [i.title for i in plan.to_create] == ["交周报"]


@pytest.mark.parametrize("kind", [RecordKind.LINK, RecordKind.IMAGE, RecordKind.FILE])
def test_external_content_only_suggests(kind: RecordKind) -> None:
    plan = plan_reminders(kind, [intent(confidence=0.99)], now=NOW, policy=POLICY)
    assert plan.to_create == []
    assert [s.reason for s in plan.suggestions] == [REASON_EXTERNAL]


def test_at_most_three_auto_reminders_rest_become_suggestions() -> None:
    intents = [intent(f"事项{i}") for i in range(5)]
    plan = plan_reminders(RecordKind.TEXT, intents, now=NOW, policy=POLICY)
    assert len(plan.to_create) == 3
    assert [s.reason for s in plan.suggestions] == [REASON_TOO_MANY, REASON_TOO_MANY]


def test_already_created_fingerprints_are_skipped_and_counted() -> None:
    first = intent("事项0")
    plan = plan_reminders(
        RecordKind.TEXT,
        [first, intent("事项1"), intent("事项2"), intent("事项3")],
        now=NOW,
        policy=POLICY,
        already_created=[first.fingerprint(), "other"],
    )
    assert [i.title for i in plan.to_create] == ["事项1"]
    assert len(plan.suggestions) == 2


def test_past_naive_untitled_and_duplicate_intents_are_dropped() -> None:
    naive = ReminderIntent("无时区", datetime(2026, 12, 8, 9, 0), None, "", 0.9, "")
    plan = plan_reminders(
        RecordKind.TEXT,
        [
            intent("过去", at=NOW - timedelta(hours=1)),
            intent("马上", at=NOW + timedelta(seconds=10)),
            naive,
            intent("   "),
            intent("重复"),
            intent("重复"),
        ],
        now=NOW,
        policy=POLICY,
    )
    assert [i.title for i in plan.to_create] == ["重复"]
    assert plan.suggestions == []


def test_thresholds_are_configurable() -> None:
    policy = ReminderPolicy(auto_confidence=0.95, suggest_confidence=0.2, max_auto=1)
    plan = plan_reminders(
        RecordKind.TEXT,
        [intent("a", confidence=0.96), intent("b", confidence=0.97), intent("c", confidence=0.3)],
        now=NOW,
        policy=policy,
    )
    assert [i.title for i in plan.to_create] == ["a"]
    assert [s.title for s in plan.suggestions] == ["b", "c"]


def test_recurring_intent_may_start_in_the_past() -> None:
    lunar = ReminderIntent(
        "外婆生日",
        NOW - timedelta(hours=2),
        "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=2",
        "",
        0.95,
        "",
    )
    plan = plan_reminders(RecordKind.TEXT, [lunar], now=NOW, policy=POLICY)
    assert [i.title for i in plan.to_create] == ["外婆生日"]
