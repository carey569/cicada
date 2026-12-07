"""命中片段（详细设计 §9.4）：纯文本 ``snippet`` + 高亮区间 ``highlights``。

偏移按字符（Unicode 码点）计，相对 ``snippet`` 本身（含开头的「…」）；不返回 HTML，由前端渲染 ``<mark>``。
"""

from collections.abc import Iterable
from dataclasses import dataclass

WINDOW = 120
LOOKBACK = 20
ELLIPSIS = "…"
_SENTENCE_START_AFTER = "。！？!?；;\n"


@dataclass(frozen=True)
class Snippet:
    """片段和高亮区间 ``[(start, end), ...]``（end 不含）。"""

    text: str
    highlights: list[tuple[int, int]]


def _fold(text: str) -> str:
    """逐字符转小写，长度不变（转小写后变成多个字符的保持原样），保证偏移对得上。"""
    return "".join(ch.lower() if len(ch.lower()) == 1 else ch for ch in text)


def find_occurrences(text: str, terms: Iterable[str]) -> list[tuple[int, int]]:
    """查询词在文本中出现的全部区间（忽略大小写），重叠的合并。"""
    folded = _fold(text)
    found: list[tuple[int, int]] = []
    for term in {_fold(t) for t in terms if t and t.strip()}:
        start = folded.find(term)
        while start != -1:
            found.append((start, start + len(term)))
            start = folded.find(term, start + 1)
    found.sort()
    merged: list[tuple[int, int]] = []
    for start, end in found:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _align_to_sentence(text: str, start: int, lookback: int) -> int:
    """窗口起点向前对齐到句首（最多回退 lookback 字）。"""
    lower = max(start - lookback, 0)
    for i in range(start - 1, lower - 1, -1):
        if text[i] in _SENTENCE_START_AFTER:
            return i + 1
    return lower if lower == 0 else start


def make_snippet(
    text: str, terms: Iterable[str], *, window: int = WINDOW, lookback: int = LOOKBACK
) -> Snippet:
    """在块文本里选包含命中最多的窗口；没有关键词命中时取开头。"""
    flat = text.replace("\r", " ").replace("\n", " ")
    hits = find_occurrences(flat, terms)
    if len(flat) <= window:
        return Snippet(flat, hits)
    if not hits:
        return Snippet(flat[:window] + ELLIPSIS, [])
    best_start, best_count = hits[0][0], -1
    for anchor, _ in hits:
        count = sum(1 for s, e in hits if s >= anchor and e <= anchor + window)
        if count > best_count:
            best_start, best_count = anchor, count
    start = _align_to_sentence(text, best_start, lookback)
    end = min(start + window, len(flat))
    if end - start < window:
        start = max(end - window, 0)
    prefix = ELLIPSIS if start > 0 else ""
    suffix = ELLIPSIS if end < len(flat) else ""
    shift = len(prefix) - start
    highlights = [
        (max(s, start) + shift, min(e, end) + shift) for s, e in hits if s < end and e > start
    ]
    return Snippet(prefix + flat[start:end] + suffix, highlights)
