"""evolution 领域规则与回滚逻辑的单元测试（不连数据库、不调模型）。"""

from datetime import UTC, datetime

import pytest

from cicada.evolution.domain.errors import (
    EvolutionNotProposedError,
    EvolutionNotRollbackableError,
    InvalidEvolutionError,
)
from cicada.evolution.domain.model import (
    EvolutionEntry,
    EvolutionImportance,
    EvolutionMechanism,
    EvolutionStatus,
    Feedback,
    FeedbackTargetType,
    Guideline,
    GuidelineScope,
    GuidelineSource,
    GuidelineStatus,
    looks_like_feedback_candidate,
    should_auto_activate_instruction,
)


def _now() -> datetime:
    return datetime(2026, 12, 24, 16, 0, tzinfo=UTC)


def test_feedback_thumb_and_rule_prefilter() -> None:
    """校验 👍/👎 构造与规则初筛。"""
    now = _now()
    fb = Feedback.thumb(target_type=FeedbackTargetType.MESSAGE, target_id="100", value=-1, now=now)
    assert fb.value == -1

    with pytest.raises(InvalidEvolutionError):
        Feedback.thumb(target_type=FeedbackTargetType.MESSAGE, target_id="100", value=0, now=now)

    assert looks_like_feedback_candidate("不对，我是 1990 年生的") is True
    assert looks_like_feedback_candidate("好的") is True
    long_normal = "请帮我详细总结一下上周二我收藏的那篇关于分布式系统一致性协议的长文章里提到的三个核心优化思路以及它们之间的权衡关系"
    assert looks_like_feedback_candidate(long_normal) is False
    assert looks_like_feedback_candidate(f"以后回答都简短一点，{long_normal}") is True

    assert should_auto_activate_instruction("以后提醒都提前 15 分钟", 0.9) is True
    assert should_auto_activate_instruction("以后提醒都提前 15 分钟", 0.7) is False
    assert should_auto_activate_instruction("回答短一点", 0.95) is False


def test_guideline_lifecycle() -> None:
    """准则创建、启用、停用、编辑。"""
    now = _now()
    g = Guideline.create(
        scope=GuidelineScope.CHAT,
        content="回答先给结论再给依据",
        source=GuidelineSource.MANUAL,
        active=False,
        now=now,
    )
    assert g.status is GuidelineStatus.PROPOSED
    g.activate(now)
    assert g.status is GuidelineStatus.ACTIVE
    assert g.activated_at == now
    g.retire(now)
    assert g.status is GuidelineStatus.RETIRED


def test_evolution_rollback_and_proposal_guards() -> None:
    """已生效条目可生成反向回滚条目；回滚记录本身和未生效提议不可再次回滚。"""
    now = _now()
    entry = EvolutionEntry(
        id=42,
        mechanism=EvolutionMechanism.GUIDELINE,
        action="guideline.activated",
        target_type="guideline",
        target_id="7",
        before=None,
        after={"guidelineId": "7", "content": "先给结论"},
        reason="用户指令",
        evidence=[],
        status=EvolutionStatus.APPLIED,
        importance=EvolutionImportance.MAJOR,
        created_at=now,
        applied_at=now,
    )
    assert entry.rollbackable is True
    entry.ensure_rollbackable()

    reverse = entry.reverse_entry(now)
    assert reverse.rollback_of == 42
    assert reverse.action == "guideline.activated.rollback"
    assert reverse.rollbackable is False
    with pytest.raises(EvolutionNotRollbackableError):
        reverse.ensure_rollbackable()

    entry.mark_rolled_back(now)
    assert entry.rollbackable is False
    with pytest.raises(EvolutionNotProposedError):
        entry.ensure_proposed()
