"""纯函数：分块、RRF 融合、命中片段（高亮偏移按码点计）。"""

import itertools
from datetime import UTC, datetime, timedelta

import pytest

from cicada.records.domain.chunking import ChunkingParams, chunk_text
from cicada.records.domain.ranking import ChunkHit, fuse, order_results
from cicada.records.domain.snippet import ELLIPSIS, find_occurrences, make_snippet


def _check_spans(text: str, params: ChunkingParams | None = None) -> list[str]:
    params = params or ChunkingParams()
    chunks = chunk_text(text, params)
    for i, chunk in enumerate(chunks):
        assert chunk.idx == i
        assert text[chunk.char_start : chunk.char_end] == chunk.text
        assert len(chunk.text) <= params.max
    # 覆盖全文：每一块的终点递增，最后一块到结尾
    if chunks:
        assert chunks[-1].char_end == len(text.rstrip()) or chunks[-1].char_end == len(text)
        ends = [c.char_end for c in chunks]
        assert ends == sorted(ends)
    return [c.text for c in chunks]


def test_empty_and_short_text() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n ") == []
    assert _check_spans("短文本") == ["短文本"]
    exactly_max = "字" * 600
    assert _check_spans(exactly_max) == [exactly_max]


def test_paragraphs_are_packed_greedily_with_overlap() -> None:
    paragraphs = [f"第{i}段。" + "内容" * 100 + "结束。" for i in range(6)]
    text = "\n\n".join(paragraphs)
    chunks = chunk_text(text)
    assert len(chunks) >= 3
    for chunk in chunks:
        assert text[chunk.char_start : chunk.char_end] == chunk.text
        assert len(chunk.text) <= 600
    # 第二块以前一块的结尾开始（重叠）
    first, second = chunks[0], chunks[1]
    assert second.char_start < first.char_end
    assert first.char_end - second.char_start <= 100


def test_overlap_aligns_to_sentence_end() -> None:
    sentence = "这是一个句子。"
    text = "\n\n".join(sentence * 40 for _ in range(3))
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for previous, current in itertools.pairwise(chunks):
        # 重叠部分从句子开头开始：前一个字符是句号
        assert text[current.char_start - 1] in "。\n"
        assert current.char_start < previous.char_end


def test_long_text_without_punctuation_is_hard_split() -> None:
    text = "无" * 2000
    chunks = _check_spans(text)
    assert len(chunks) >= 4
    assert all(len(c) <= 600 for c in chunks)
    assert "".join(chunks).count("无") >= 2000


def test_long_paragraph_is_split_into_sentences() -> None:
    text = "".join(f"第{i}句话有一些内容！" for i in range(200))
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for chunk in chunks[1:]:
        assert text[chunk.char_start - 1] == "！"


@pytest.mark.parametrize("overlap", [0, 50])
def test_custom_params(overlap: int) -> None:
    params = ChunkingParams(target=100, max=120, overlap=overlap)
    text = "\n\n".join("段落内容。" * 10 for _ in range(10))
    texts = _check_spans(text, params)
    assert len(texts) > 5


# -- RRF -----------------------------------------------------------------------


def hit(chunk_id: int, record_id: int) -> ChunkHit:
    return ChunkHit(chunk_id=chunk_id, record_id=record_id, idx=0, text=f"块{chunk_id}")


def test_rrf_ranks_hits_found_by_both_paths_first() -> None:
    vector = [hit(1, 10), hit(2, 20), hit(3, 30)]
    keyword = [hit(3, 30), hit(4, 40)]
    fused = fuse(vector, keyword)
    assert fused[0].record_id == 30
    assert fused[0].score == pytest.approx(1 / 63 + 1 / 61)
    assert fused[1].record_id == 10
    assert {r.record_id for r in fused[2:]} == {20, 40}  # 都是第 2 名，分数相同


def test_rrf_takes_best_chunk_per_record_without_summing() -> None:
    vector = [hit(1, 10), hit(2, 10), hit(3, 20)]
    fused = fuse(vector, [])
    by_record = {r.record_id: r for r in fused}
    assert by_record[10].score == pytest.approx(1 / 61)
    assert by_record[10].best_chunk.chunk_id == 1


def test_equal_scores_are_ordered_by_capture_time() -> None:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    fused = fuse([hit(1, 10)], [hit(2, 20)])
    assert fused[0].score == fused[1].score
    ordered = order_results(fused, {10: now - timedelta(days=1), 20: now})
    assert [r.record_id for r in ordered] == [20, 10]


# -- 命中片段 -----------------------------------------------------------------------


def test_snippet_of_short_text_keeps_all_highlights_in_code_points() -> None:
    snippet = make_snippet("今天早上跑了 5 公里，😀 跑步很开心", ["公里", "跑步"])
    assert snippet.text == "今天早上跑了 5 公里，😀 跑步很开心"
    assert [snippet.text[s:e] for s, e in snippet.highlights] == ["公里", "跑步"]
    # 表情是一个码点（UTF-16 里是两个码元，那样「跑步」会从 15 开始）
    assert snippet.highlights[1] == (14, 16)


def test_snippet_picks_densest_window_and_adds_ellipsis() -> None:
    text = "无关内容。" * 40 + "这里讲跑步，跑步很重要，跑步。" + "其它内容。" * 40
    snippet = make_snippet(text, ["跑步"])
    assert snippet.text.startswith(ELLIPSIS)
    assert snippet.text.endswith(ELLIPSIS)
    assert len(snippet.text) <= 122
    assert [snippet.text[s:e] for s, e in snippet.highlights] == ["跑步"] * 3
    # 起点对齐到句首（前一个字是句号）
    assert snippet.text[1:3] == "这里"


def test_snippet_without_keyword_hits_takes_head() -> None:
    text = "向量命中的块。" * 50
    snippet = make_snippet(text, ["不存在"])
    assert snippet.text == text[:120] + ELLIPSIS
    assert snippet.highlights == []


def test_occurrences_are_case_insensitive_and_merged() -> None:
    assert find_occurrences("RRF and rrf", ["rrf"]) == [(0, 3), (8, 11)]
    assert find_occurrences("机器学习", ["机器", "器学"]) == [(0, 3)]
    assert find_occurrences("x", ["", " "]) == []
