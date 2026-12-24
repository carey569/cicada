"""memory 领域与规则的单元测试（不连数据库、不调外部模型）。"""

from datetime import UTC, date, datetime, timedelta

import pytest

from cicada.memory.domain.errors import PinnedMemoryError
from cicada.memory.domain.model import (
    Memory,
    MemoryKind,
    MemoryStatus,
    ProfileSection,
    SourceRef,
    compute_profile_diff,
    parse_profile_items,
    render_profile_markdown,
    validate_generated_section_body,
)
from cicada.memory.domain.rules import (
    FastPathOutcome,
    SimilarMemory,
    decide_fast_path,
    memory_score,
    should_become_dormant,
)


def _now() -> datetime:
    return datetime(2026, 12, 24, 15, 0, tzinfo=UTC)


def test_memory_merge_and_pinned_protection() -> None:
    """固定记忆不能被自动取代，合并只加证据不改内容；普通记忆按概率公式提升置信度。"""
    now = _now()
    normal = Memory.create(
        kind=MemoryKind.PREFERENCE,
        content="用户喜欢喝美式咖啡",
        confidence=0.6,
        importance=3,
        now=now,
    )
    normal.id = 1
    normal.merge_evidence(
        "用户偏爱冰美式咖啡", 0.5, SourceRef("record", "10", "喝了杯冰美式"), now=now
    )
    assert normal.content == "用户偏爱冰美式咖啡"
    assert normal.confidence == pytest.approx(0.8)
    assert len(normal.source_refs) == 1

    pinned = Memory.create(
        kind=MemoryKind.FACT,
        content="用户对花生过敏",
        pinned=True,
        importance=5,
        now=now,
    )
    pinned.id = 2
    assert pinned.confidence == 1.0
    pinned.merge_evidence("改写内容", 0.9, SourceRef("record", "11", "花生"), now=now)
    assert pinned.content == "用户对花生过敏"
    assert len(pinned.source_refs) == 1

    with pytest.raises(PinnedMemoryError):
        pinned.supersede(3, date(2026, 12, 24), now=now)


def test_source_deleted_retracts_single_source_non_pinned() -> None:
    """删除唯一来源时，非固定记忆自动标为 retracted；固定记忆保留。"""
    now = _now()
    m1 = Memory.create(
        kind=MemoryKind.FACT,
        content="用户打算去京都旅行",
        source_refs=(SourceRef("record", "99", "去京都"),),
        now=now,
    )
    assert m1.remove_source_ref("record", "99", now=now) is True
    assert m1.status is MemoryStatus.RETRACTED

    m2 = Memory.create(
        kind=MemoryKind.FACT,
        content="用户对花生过敏",
        pinned=True,
        source_refs=(SourceRef("record", "99", "花生"),),
        now=now,
    )
    assert m2.remove_source_ref("record", "99", now=now) is False
    assert m2.status is MemoryStatus.ACTIVE


def test_fast_path_consolidation_decisions() -> None:
    """验证 §2.4 合并快速路径：无相似→新增，retracted ≥0.9→忽略，active ≥0.95→仅加证据，其它→模型判断。"""
    now = _now()
    active = Memory.create(kind=MemoryKind.FACT, content="用户住在上海", now=now)
    retracted = Memory.create(kind=MemoryKind.FACT, content="用户住在杭州", now=now)
    retracted.retract(now=now)

    assert decide_fast_path([]).outcome is FastPathOutcome.ADD
    assert decide_fast_path([SimilarMemory(active, 0.70)]).outcome is FastPathOutcome.ADD
    assert (
        decide_fast_path([SimilarMemory(retracted, 0.91)]).outcome
        is FastPathOutcome.IGNORE_RETRACTED
    )
    assert decide_fast_path([SimilarMemory(active, 0.96)]).outcome is FastPathOutcome.DEDUPE_ACTIVE
    assert decide_fast_path([SimilarMemory(active, 0.85)]).outcome is FastPathOutcome.NEEDS_JUDGE


def test_memory_scoring_and_dormant_threshold() -> None:
    """固定记忆不随时间衰减且不进入 dormant；长期未用的低重要度普通记忆分数下降。"""
    now = _now()
    old_time = now - timedelta(days=400)
    pinned = Memory.create(
        kind=MemoryKind.GOAL, content="学会日语", pinned=True, importance=3, now=old_time
    )
    fresh = Memory.create(
        kind=MemoryKind.GOAL, content="每天跑步", confidence=0.8, importance=3, now=now
    )
    stale = Memory.create(
        kind=MemoryKind.HABIT_PATTERN,
        content="偶尔喝茶",
        confidence=0.4,
        importance=1,
        now=old_time,
    )

    assert memory_score(1.0, pinned, now) > memory_score(1.0, stale, now)
    assert memory_score(1.0, fresh, now) > memory_score(1.0, stale, now)
    assert should_become_dormant(pinned, now) is False
    assert should_become_dormant(fresh, now) is False


def test_profile_citation_validation_and_rendering() -> None:
    """验证画像 [m:id] 校验、去标注渲染和 unified_diff。"""
    body = "- 从事后端开发，熟悉 Python [m:1][m:2]\n- 正在开发个人第二大脑 Cicada [m:3]"
    assert validate_generated_section_body(body, [1, 2, 3]) is True
    assert validate_generated_section_body(body, [1, 2]) is False
    assert validate_generated_section_body("- 没有引用的要点", [1]) is False
    assert validate_generated_section_body("（暂无）", []) is True

    items = parse_profile_items(body)
    assert len(items) == 2
    assert items[0].text == "从事后端开发，熟悉 Python"
    assert items[0].memory_ids == ("1", "2")

    s1 = (ProfileSection("work", "工作与项目", body, False, (1, 2, 3)),)
    md = render_profile_markdown(s1)
    assert "[m:" not in md
    assert "### 工作与项目" in md
    assert "从事后端开发，熟悉 Python" in md

    s2 = (ProfileSection("work", "工作与项目", "- 转向架构设计 [m:4]", False, (4,)),)
    diff = compute_profile_diff(s1, s2)
    assert diff is not None
    assert "-从事后端开发" in diff or "转向架构设计" in diff
