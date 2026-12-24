"""memory 领域纯规则：打分、降权阈值、合并快速路径（自进化详细设计 §2.4、§2.6）。"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .model import Memory, MemoryKind, MemoryStatus

HALF_LIFE_DAYS: dict[MemoryKind, float] = {
    MemoryKind.FACT: 365.0,
    MemoryKind.PERSON: 365.0,
    MemoryKind.VALUE: 730.0,
    MemoryKind.PREFERENCE: 180.0,
    MemoryKind.GOAL: 90.0,
    MemoryKind.HABIT_PATTERN: 60.0,
}

MIN_EXTRACT_CONFIDENCE = 0.4
SIMILAR_THRESHOLD = 0.75
RETRACTED_IGNORE_THRESHOLD = 0.90
ACTIVE_DEDUPE_THRESHOLD = 0.95
DORMANT_STRENGTH_THRESHOLD = 0.30
DORMANT_UNUSED_DAYS = 180


def memory_strength(memory: Memory, now: datetime, *, half_life_scale: float = 1.0) -> float:
    """不含相似度项的记忆固有强度：``(0.5 + 0.5r) × w_i × w_u × w_c``。"""
    if memory.pinned:
        freshness = 1.0
    else:
        anchor = memory.last_accessed_at or memory.updated_at or memory.created_at or now
        age_days = max((now - anchor).total_seconds() / 86_400.0, 0.0)
        half_life = max(HALF_LIFE_DAYS[memory.kind] * half_life_scale, 1.0)
        freshness = 0.5 ** (age_days / half_life)
    w_i = 0.6 + 0.1 * memory.importance
    w_u = min(1.3, 1.0 + 0.1 * math.log1p(max(memory.access_count, 0)))
    w_c = 0.5 + 0.5 * memory.confidence
    return (0.5 + 0.5 * freshness) * w_i * w_u * w_c


def memory_score(
    similarity: float, memory: Memory, now: datetime, *, half_life_scale: float = 1.0
) -> float:
    """检索与画像选材综合得分（§2.6）。"""
    sim = max(0.0, min(1.0, similarity))
    return sim * memory_strength(memory, now, half_life_scale=half_life_scale)


def should_become_dormant(memory: Memory, now: datetime, *, half_life_scale: float = 1.0) -> bool:
    """非固定、active、强度 < 0.3 且超过 180 天未使用的记忆进入 dormant。"""
    if memory.pinned or memory.status is not MemoryStatus.ACTIVE:
        return False
    anchor = memory.last_accessed_at or memory.updated_at or memory.created_at or now
    unused_days = (now - anchor).total_seconds() / 86_400.0
    if unused_days < DORMANT_UNUSED_DAYS:
        return False
    return (
        memory_strength(memory, now, half_life_scale=half_life_scale) < DORMANT_STRENGTH_THRESHOLD
    )


@dataclass(frozen=True)
class SimilarMemory:
    """向量检索命中的相似记忆。"""

    memory: Memory
    similarity: float


class FastPathOutcome(StrEnum):
    """不调模型就能直接决定的合并结果。"""

    ADD = "add"
    IGNORE_RETRACTED = "ignore_retracted"
    DEDUPE_ACTIVE = "dedupe_active"
    NEEDS_JUDGE = "needs_judge"


@dataclass(frozen=True)
class FastPathDecision:
    """快速路径判断结果。"""

    outcome: FastPathOutcome
    target: Memory | None = None


def decide_fast_path(similar: Sequence[SimilarMemory]) -> FastPathDecision:
    """按 §2.4 规则判断能否跳过合并模型。

    1. 没有任何 ≥ 0.75 的相似记忆 → 直接新增；
    2. 与某条 ``retracted`` 记忆相似度 ≥ 0.90 → 忽略（用户删过的不再自动加回）；
    3. 与某条 ``active`` 记忆相似度 ≥ 0.95 → 忽略新增，只给该条补充证据；
    4. 其余情况 → 交给 ``fast`` 角色判断（ADD / MERGE / SUPERSEDE / NOOP）。
    """
    candidates = [s for s in similar if s.similarity >= SIMILAR_THRESHOLD]
    if not candidates:
        return FastPathDecision(FastPathOutcome.ADD)
    ordered = sorted(candidates, key=lambda s: s.similarity, reverse=True)
    for item in ordered:
        if (
            item.memory.status is MemoryStatus.RETRACTED
            and item.similarity >= RETRACTED_IGNORE_THRESHOLD
        ):
            return FastPathDecision(FastPathOutcome.IGNORE_RETRACTED, item.memory)
    for item in ordered:
        if item.memory.status is MemoryStatus.ACTIVE and item.similarity >= ACTIVE_DEDUPE_THRESHOLD:
            return FastPathDecision(FastPathOutcome.DEDUPE_ACTIVE, item.memory)
    return FastPathDecision(FastPathOutcome.NEEDS_JUDGE)
