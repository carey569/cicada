"""jieba 分词：后处理、停用词、标签作为整词、索引分词与查询分词能互相命中、自定义词典。"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from cicada.records.adapters.db.search_index import keyword_query_text
from cicada.records.adapters.search.jieba_tokenizer import JiebaTokenizer, postprocess


@pytest.fixture
async def tokenizer() -> AsyncIterator[JiebaTokenizer]:
    words = JiebaTokenizer()
    await words.warm_up()
    try:
        yield words
    finally:
        words.close()


def test_postprocess_normalizes_and_drops_noise() -> None:
    assert postprocess(["ＡＢＣ", "  ", "，", "的", "了", "Hello", "!!", "5", "跑步"]) == [
        "abc",
        "hello",
        "5",
        "跑步",
    ]


async def test_index_and_query_tokens_match(tokenizer: JiebaTokenizer) -> None:
    index = await tokenizer.for_index("今天早上在滨江跑了 5 公里，配速比上周快了 20 秒")
    query = await tokenizer.for_query("跑了多少公里")
    assert "公里" in index
    assert "的" not in index
    assert set(query) & set(index)
    assert await tokenizer.for_index("   ") == []
    assert await tokenizer.for_query("") == []


async def test_search_mode_cuts_short_words_out_of_long_words(tokenizer: JiebaTokenizer) -> None:
    index = await tokenizer.for_index("中华人民共和国")
    assert "中华人民共和国" in index
    assert "人民" in index


async def test_tags_become_whole_words(tokenizer: JiebaTokenizer) -> None:
    before = await tokenizer.for_query("我在学向量检索融合")
    assert "向量检索融合" not in before
    await tokenizer.add_words(["向量检索融合"])
    after = await tokenizer.for_query("我在学向量检索融合")
    assert "向量检索融合" in after
    await tokenizer.add_words(["向量检索融合", "  "])  # 重复和空白不再加


async def test_user_dictionary_is_loaded(tmp_path: Path) -> None:
    dictionary = tmp_path / "dict.txt"
    dictionary.write_text("蝉鸣第二大脑 100000 n\n", encoding="utf-8")
    words = JiebaTokenizer(user_dict=dictionary)
    try:
        await words.warm_up(["倒数排名融合"])
        assert "蝉鸣第二大脑" in await words.for_query("这是蝉鸣第二大脑项目")
        assert "倒数排名融合" in await words.for_query("讲倒数排名融合的文章")
    finally:
        words.close()


def test_keyword_query_text_quotes_tokens_and_cannot_break_syntax() -> None:
    assert keyword_query_text(["跑步", "公里", "跑步"]) == '"跑步" OR "公里"'
    assert keyword_query_text(['a"b', '"', "or"]) == '"a b" OR "or"'
    assert keyword_query_text([]) == ""
