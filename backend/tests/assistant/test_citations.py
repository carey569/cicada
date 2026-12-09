"""引用识别：切成两半的引用、多种写法、同一 ID 只发一次、补全顺序、查不到的 ID（§11 用例 2、3）。"""

from cicada.assistant.app.kernel.citations import CitationTracker, RecordResolver, citation_ids
from cicada.assistant.domain.model import CitationRef
from tests.assistant.fakes import NOW, FakeRecords, StoredRecord


def ref(record_id: str, title: str = "标题") -> CitationRef:
    return CitationRef(
        record_id=record_id, kind="text", title=title, snippet="片段", created_at=NOW
    )


def test_citation_ids_formats() -> None:
    text = "跑了 3 次 [#123][#126]，另见 [#130, #131] 和 [#140、#141]，[#12a] 和 [abc] 不算"
    assert citation_ids(text) == ["123", "126", "130", "131", "140", "141"]


def test_citation_ids_full_width_forms() -> None:
    """模型偶尔写出全角括号或全角 #，同样识别。"""
    text = "去了黄山【#1】【#4】，另见［#7］和 [＃8]，以及【#9、#10】"
    assert citation_ids(text) == ["1", "4", "7", "8", "9", "10"]


async def test_full_width_citation_split_across_deltas() -> None:
    resolver = RecordResolver(None)
    resolver.remember([ref("1"), ref("4")])
    tracker = CitationTracker(resolver)
    found: list[str] = []
    for delta in ["看到了云海【#", "1】【#4", "】。"]:
        found += [r.record_id for r in await tracker.feed(delta)]
    found += [r.record_id for r in await tracker.flush()]
    assert found == ["1", "4"]


async def test_split_citation_and_dedupe() -> None:
    resolver = RecordResolver(None)
    resolver.remember([ref("123"), ref("456")])
    tracker = CitationTracker(resolver)
    found: list[str] = []
    for delta in ["你上周跑了 3 次 [#1", "23]，配速", "提高了 [#123][", "#456]。"]:
        found += [r.record_id for r in await tracker.feed(delta)]
    found += [r.record_id for r in await tracker.flush()]
    assert found == ["123", "456"]
    assert tracker.invalid == 0


async def test_citation_emitted_as_soon_as_closed() -> None:
    resolver = RecordResolver(None)
    resolver.remember([ref("7")])
    tracker = CitationTracker(resolver)
    assert await tracker.feed("见 [#7") == []
    assert [r.record_id for r in await tracker.feed("]")] == ["7"]


async def test_unknown_ids_count_as_invalid() -> None:
    tracker = CitationTracker(RecordResolver(FakeRecords()))
    assert await tracker.feed("记录 [#999] 说 [#999]") == []
    assert tracker.invalid == 1


async def test_resolver_falls_back_to_record_search() -> None:
    """引用了前几轮查到的记录：通过 RecordSearch.get 补全标题，没有标题时用正文开头。"""
    records = FakeRecords(
        [
            StoredRecord("5", "link", "跑步指南", "正文" * 100, NOW),
            StoredRecord("6", "text", None, "周六早上跑了 5 公里", NOW),
        ]
    )
    tracker = CitationTracker(RecordResolver(records))
    found = await tracker.feed("见 [#5] 和 [#6]")
    assert [(r.record_id, r.kind, r.title) for r in found] == [
        ("5", "link", "跑步指南"),
        ("6", "text", "周六早上跑了 5 公里"),
    ]
    assert len(found[0].snippet) == 120


async def test_unclosed_tail_is_bounded() -> None:
    resolver = RecordResolver(None)
    resolver.remember([ref("1")])
    tracker = CitationTracker(resolver)
    await tracker.feed("[" + "x" * 100)
    assert [r.record_id for r in await tracker.feed("[#1]")] == ["1"]
