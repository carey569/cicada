"""分块（详细设计 §8.1）：纯函数。

输入是规范化后的可检索文本（``Record.indexable_text()``）。按段落、句子贪心装箱，相邻块重叠约 50 字；
每块的 ``[char_start, char_end)`` 是它在输入文本里的位置，``text[char_start:char_end]`` 就是块文本。
"""

import re
from dataclasses import dataclass

SENTENCE_END = "。！？!?；;\n"
_PARAGRAPH_RE = re.compile(r"\n\s*\n")


@dataclass(frozen=True)
class ChunkingParams:
    """目标、上限、重叠（字）。"""

    target: int = 500
    max: int = 600
    overlap: int = 50
    overlap_search: int = 100


@dataclass(frozen=True)
class TextSpan:
    """一块：在输入文本里的位置和内容。"""

    idx: int
    char_start: int
    char_end: int
    text: str


def _paragraph_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    for match in _PARAGRAPH_RE.finditer(text):
        if match.start() > start:
            spans.append((start, match.start()))
        start = match.end()
    if start < len(text):
        spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def _sentence_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = start
    for i in range(start, end):
        if text[i] in SENTENCE_END:
            spans.append((cursor, i + 1))
            cursor = i + 1
    if cursor < end:
        spans.append((cursor, end))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def _hard_split(start: int, end: int, size: int) -> list[tuple[int, int]]:
    return [(s, min(s + size, end)) for s in range(start, end, size)]


def _units(text: str, params: ChunkingParams) -> list[tuple[int, int]]:
    """段落；超长段落切成句子；仍超长的句子按上限硬切。"""
    units: list[tuple[int, int]] = []
    for p_start, p_end in _paragraph_spans(text):
        if p_end - p_start <= params.max:
            units.append((p_start, p_end))
            continue
        for s_start, s_end in _sentence_spans(text, p_start, p_end):
            if s_end - s_start <= params.max:
                units.append((s_start, s_end))
            else:
                units.extend(_hard_split(s_start, s_end, params.max))
    return units


def _overlap_start(text: str, prev_start: int, prev_end: int, params: ChunkingParams) -> int:
    """新块的起点：前一块末尾约 50 字处，对齐到最近的句末标点之后；末尾 100 字内找不到就取 50 字。"""
    if params.overlap <= 0:
        return prev_end
    default = max(prev_end - params.overlap, prev_start)
    window_start = max(prev_end - params.overlap_search, prev_start)
    boundaries = [i + 1 for i in range(window_start, prev_end - 1) if text[i] in SENTENCE_END]
    if not boundaries:
        return default
    return min(boundaries, key=lambda b: (abs(b - default), b))


def chunk_text(text: str, params: ChunkingParams | None = None) -> list[TextSpan]:
    """把可检索文本切成块。空文本不产生块；全文不超过上限时只有一块。"""
    params = params or ChunkingParams()
    if not text.strip():
        return []
    if len(text) <= params.max:
        return [TextSpan(0, 0, len(text), text)]
    spans: list[tuple[int, int]] = []
    current_start: int | None = None
    current_end = 0
    content_start = 0
    for u_start, u_end in _units(text, params):
        if current_start is None:
            current_start, content_start, current_end = u_start, u_start, u_end
            continue
        if u_end - current_start > params.target and current_end > content_start:
            spans.append((current_start, current_end))
            overlap = _overlap_start(text, current_start, current_end, params)
            current_start = max(overlap, u_end - params.max) if overlap < u_start else u_start
            content_start = u_start
        current_end = u_end
    if current_start is not None:
        spans.append((current_start, current_end))
    return [TextSpan(i, s, e, text[s:e]) for i, (s, e) in enumerate(spans)]


@dataclass(frozen=True)
class Chunk:
    """写进 ``chunks`` 表的一块（派生数据，一条记录的分块总是整体替换）。

    Attributes:
        idx: 序号，从 0 开始。
        text: 块文本。
        char_start: 在可检索文本中的起点。
        char_end: 终点（不含）。
        index_tokens: 块文本的索引分词（权重 D）。
        label_tokens: 第 0 块额外带上的标题、标签、摘要分词（权重 A）；其它块为空。
        embedding: 向量；嵌入失败时为 None。
        embed_model: 算向量用的模型 ID。
    """

    idx: int
    text: str
    char_start: int
    char_end: int
    index_tokens: tuple[str, ...] = ()
    label_tokens: tuple[str, ...] = ()
    embedding: tuple[float, ...] | None = None
    embed_model: str | None = None
