"""混合检索（真实数据库，向量用字符词袋的假嵌入）：两路召回、融合、过滤、降级、片段、标签修改后可搜。"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.records.adapters.db.search_index import PgSearchIndex
from cicada.records.app.ports import SearchFilter
from cicada.records.domain.model import RecordKind
from tests.records.support import (
    RECORDS,
    RecordsHarness,
    char_vector,
    enrichment,
    records_app,
)


async def seed(h: RecordsHarness, items: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """逐条新建并加工（每条一个脚本化的加工结果）。"""
    ids = []
    for content, output in items:
        created = await h.create(content)
        h.chat.script([output])
        assert await h.run_jobs() == []
        ids.append(created["id"])
    return ids


async def search(h: RecordsHarness, **params: Any) -> dict[str, Any]:
    response = await h.client.get(RECORDS, params=params)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def test_keyword_and_vector_paths_are_fused(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        run, paper, cook = await seed(
            h,
            [
                ("今天早上在滨江跑了 5 公里，配速比上周快", enrichment("晨跑", tags=["运动"])),
                ("读了一篇讲倒数排名融合的论文", enrichment("读论文", tags=["检索"])),
                ("晚饭做了番茄炒蛋", enrichment("做饭", tags=["生活"])),
            ],
        )
        data = await search(h, q="公里 配速")
        assert data["items"][0]["id"] == run
        assert data["degraded"] == []
        match = data["items"][0]["match"]
        assert match["score"] > 0
        snippet = match["snippet"]
        assert [snippet[s:e] for s, e in match["highlights"]] == ["公里", "配速"]
        # 标签是 A 权重：按标签也能搜到
        data = await search(h, q="检索")
        assert [i["id"] for i in data["items"]][:1] == [paper]
        # 完全无关的词：关键词没有命中、向量相似度低于阈值
        data = await search(h, q="量子力学")
        assert data["items"] == []
        assert data["total"] == 0
        assert cook


async def test_filters_kind_tag_time_and_pagination(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        ids = await seed(
            h,
            [
                (f"第{i}次跑步记录，跑了 {i} 公里", enrichment(f"跑步{i}", tags=["运动"]))
                for i in range(5)
            ],
        )
        link = await h.create("跑步装备 https://example.com/shoes")
        h.chat.script([enrichment("跑鞋", tags=["装备"])])
        assert await h.run_jobs() == []
        data = await search(h, q="跑步", pageSize=2, page=1)
        assert data["total"] == 6
        assert len(data["items"]) == 2
        assert data["page"] == 1
        assert data["pageSize"] == 2
        page3 = await search(h, q="跑步", pageSize=2, page=3)
        assert len(page3["items"]) == 2
        all_ids = {i["id"] for i in (await search(h, q="跑步", pageSize=10))["items"]}
        assert all_ids == {*ids, link["id"]}
        data = await search(h, q="跑步", kind="link")
        assert [i["id"] for i in data["items"]] == [link["id"]]
        data = await search(h, q="跑步", tag=["运动"])
        assert {i["id"] for i in data["items"]} == set(ids)
        data = await search(h, q="跑步", tag=["运动", "装备"])
        assert data["items"] == []
        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        data = await search(h, q="跑步", since=future)
        assert data["items"] == []
        data = await search(h, q="跑步", until=future, kind=["text", "audio"])
        assert len(data["items"]) == 5


async def test_vector_only_when_query_has_no_tokens_and_keyword_only_when_degraded(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        [first] = await seed(h, [("！！！？？？", enrichment("标点"))])
        data = await search(h, q="！！！？？？")
        assert [i["id"] for i in data["items"]] == [first]
        assert data["items"][0]["match"]["highlights"] == []
        h.embedder.fail = True
        data = await search(h, q="！！！？？？")
        assert data["items"] == []
        assert data["degraded"] == ["vector"]


async def test_deleted_records_are_not_found_and_tag_edit_is_searchable(
    settings: Settings, database: Database
) -> None:
    async with records_app(settings) as h:
        keep, gone = await seed(
            h,
            [
                ("周末去了植物园", enrichment("植物园")),
                ("周末去了动物园", enrichment("动物园")),
            ],
        )
        assert (await h.client.delete(f"{RECORDS}/{gone}")).status_code == 200
        data = await search(h, q="周末")
        assert [i["id"] for i in data["items"]] == [keep]
        assert (await search(h, q="亲子活动"))["items"] == []
        patched = await h.client.patch(f"{RECORDS}/{keep}", json={"tags": ["亲子活动"]})
        assert patched.status_code == 200
        data = await search(h, q="亲子活动")
        assert [i["id"] for i in data["items"]] == [keep]


async def test_status_filter_is_only_for_list(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        response = await h.client.get(RECORDS, params={"q": "x", "status": "ready"})
        assert response.status_code == 400
        assert response.json()["code"] == "INVALID_ARGUMENT"


async def test_pg_search_index_directly(settings: Settings, database: Database) -> None:
    async with records_app(settings) as h:
        [record_id] = await seed(h, [("向量检索直接测试", enrichment("向量"))])
        index = PgSearchIndex(database.session_factory)
        hits = await index.vector_candidates(
            char_vector("向量\n向量检索直接测试"), "test/char-bag@1024", SearchFilter(), 5
        )
        assert hits[0].record_id == int(record_id)
        assert hits[0].score == pytest.approx(1.0, abs=1e-6)
        assert (
            await index.vector_candidates(char_vector("x"), "other-model", SearchFilter(), 5) == []
        )
        assert (
            await index.vector_candidates(
                char_vector("x"), "test/char-bag@1024", SearchFilter(kinds=(RecordKind.AUDIO,)), 5
            )
            == []
        )
        hits = await index.keyword_candidates(["检索"], SearchFilter(), 5)
        assert [h.record_id for h in hits] == [int(record_id)]
        assert await index.keyword_candidates([], SearchFilter(), 5) == []
        assert await index.keyword_candidates(['"'], SearchFilter(), 5) == []
