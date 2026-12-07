"""混合检索的融合（详细设计 §9.3）：RRF 在分块上算，再按记录聚合（取最好的一块，不累加）。"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

RRF_K = 60


@dataclass(frozen=True)
class ChunkHit:
    """一路召回命中的一块。``score`` 是这一路自己的分数（相似度或 ts_rank），只用于排查。"""

    chunk_id: int
    record_id: int
    idx: int
    text: str
    score: float = 0.0


@dataclass(frozen=True)
class RecordScore:
    """一条记录的融合分数和它最好的那一块。"""

    record_id: int
    score: float
    best_chunk: ChunkHit


def fuse(
    vector_hits: Sequence[ChunkHit], keyword_hits: Sequence[ChunkHit], k: int = RRF_K
) -> list[RecordScore]:
    """倒数排名融合：两路都命中的块分数相加；每条记录取最高分的块。按分数降序返回。"""
    chunk_scores: dict[int, float] = defaultdict(float)
    for hits in (vector_hits, keyword_hits):
        for rank, hit in enumerate(hits, start=1):
            chunk_scores[hit.chunk_id] += 1.0 / (k + rank)
    best: dict[int, RecordScore] = {}
    for hit in {h.chunk_id: h for h in [*vector_hits, *keyword_hits]}.values():
        score = chunk_scores[hit.chunk_id]
        current = best.get(hit.record_id)
        if current is None or score > current.score:
            best[hit.record_id] = RecordScore(hit.record_id, score, hit)
    return sorted(best.values(), key=lambda r: r.score, reverse=True)


def order_results(
    scores: Sequence[RecordScore], captured_at: dict[int, datetime]
) -> list[RecordScore]:
    """最终排序：分数高的在前；分数相同时记下时间新的在前，再按 ID 新的在前。"""
    return sorted(
        scores,
        key=lambda r: (
            -r.score,
            -(captured_at[r.record_id].timestamp() if r.record_id in captured_at else 0.0),
            -r.record_id,
        ),
    )
