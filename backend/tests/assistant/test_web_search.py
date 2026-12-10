"""联网搜索：``web_search`` 工具、提示片段、防外发钩子（同时出现外部内容和用户记录时拒绝、每轮次数上限）。"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from cicada.assistant.app.core import register_web_search
from cicada.assistant.app.hooks.external_guard import (
    MIXED_REASON,
    context_sources,
    limit_reason,
)
from cicada.assistant.app.kernel.components import AgentComponents
from cicada.assistant.app.kernel.events import ToolStarted
from cicada.assistant.app.kernel.tools import ContentSource
from cicada.assistant.app.ports import WebPage, WebSearchFailed
from cicada.assistant.app.prompts import BASE_PROMPT
from cicada.assistant.app.tools.web import RESULT_NOTE, WEB_SEARCH_PROMPT
from cicada.assistant.domain.model import LogMessage, Role
from cicada.assistant.module import AssistantSettings
from tests.assistant.fakes import NOW, Harness, ScriptedChatModel, Step, StoredRecord, call

WEATHER = WebPage(
    title="合肥天气预报",
    url="https://www.weather.com.cn/weather/101220101.shtml",
    site="中国天气网",
    content="今天多云，3～12℃，东北风 2 级",
    published_at=datetime(2026, 12, 7, 0, 30, tzinfo=UTC),
)
NOTE = StoredRecord("5", "text", "跑步计划", "下周六去天鹅湖跑 10 公里", NOW - timedelta(days=1))
ARTICLE = StoredRecord("6", "link", "一篇文章", "网页正文……", NOW - timedelta(days=2))


@dataclass
class FakeWebSearch:
    pages: list[WebPage] = field(default_factory=lambda: [WEATHER])
    error: str | None = None
    queries: list[tuple[str, str, int]] = field(default_factory=list)

    async def search(self, query: str, *, freshness: str, count: int) -> list[WebPage]:
        self.queries.append((query, freshness, count))
        if self.error is not None:
            raise WebSearchFailed(self.error)
        return list(self.pages)


def harness_with_search(
    steps: list[Step],
    search: FakeWebSearch,
    *,
    records: tuple[StoredRecord, ...] = (),
    max_per_turn: int = 5,
) -> Harness:
    def extra(components: AgentComponents) -> None:
        register_web_search(components, search=search, max_per_turn=max_per_turn)

    return Harness(ScriptedChatModel(steps), records=records, extra=extra)


def web(call_id: str, query: str = "合肥 今天 天气") -> Step:
    return Step(tool_calls=[call(call_id, "web_search", {"query": query})])


async def test_web_search_result_prompt_and_label() -> None:
    search = FakeWebSearch()
    harness = harness_with_search([web("w1"), Step(text="今天多云")], search)
    run = await harness.ask("查询下合肥天气", await harness.new_conversation())
    assert search.queries == [("合肥 今天 天气", "noLimit", 8)]
    assert ToolStarted("w1", "web_search", "联网搜索：合肥 今天 天气") in run.events
    [result] = harness.tool_results(run.started.turn_id)
    assert result == {
        "query": "合肥 今天 天气",
        "results": [
            {
                "n": 1,
                "title": "合肥天气预报",
                "site": "中国天气网",
                "url": "https://www.weather.com.cn/weather/101220101.shtml",
                "content": "今天多云，3～12℃，东北风 2 级",
                "published": "2026-12-07 08:30 星期一",
            }
        ],
        "count": 1,
        "note": RESULT_NOTE,
    }
    tool_message = next(
        m for m in harness.turn_messages(run.started.turn_id) if m.role is Role.TOOL
    )
    assert tool_message.meta["sources"] == ["external"]
    request = harness.model.requests[0]
    assert request.system == f"{BASE_PROMPT}\n\n{WEB_SEARCH_PROMPT}"
    assert request.tools[-1].name == "web_search"


async def test_without_search_service_tool_is_absent() -> None:
    harness = Harness(ScriptedChatModel([Step(text="我没法联网")]))
    await harness.ask("查询下合肥天气", await harness.new_conversation())
    request = harness.model.requests[0]
    assert "web_search" not in [t.name for t in request.tools]
    assert request.system == BASE_PROMPT


async def test_search_failure_is_returned_to_model() -> None:
    search = FakeWebSearch(error="联网搜索服务余额不足，请到博查开放平台充值")
    harness = harness_with_search([web("w1"), Step(text="余额不足")], search)
    run = await harness.ask("查天气", await harness.new_conversation())
    assert harness.tool_results(run.started.turn_id) == [
        {"error": "WEB_SEARCH_FAILED", "message": "联网搜索服务余额不足，请到博查开放平台充值"}
    ]


async def test_own_notes_then_search_once_then_blocked() -> None:
    """自己的文字记录 + 一次搜索可以；搜索结果进来之后（外部内容 + 记录）不能再搜。"""
    search = FakeWebSearch()
    steps = [
        Step(tool_calls=[call("s", "search_records", {"query": "跑步"})]),
        web("w1", "合肥 周六 天气"),
        web("w2", "合肥 周六 降雨"),
        Step(text="周六多云"),
    ]
    harness = harness_with_search(steps, search, records=(NOTE,))
    run = await harness.ask("我周六跑步那天天气怎么样", await harness.new_conversation())
    results = harness.tool_results(run.started.turn_id)
    assert results[1]["count"] == 1
    assert results[2] == {"error": "PERMISSION_DENIED", "message": MIXED_REASON}
    assert [q for q, _, _ in search.queries] == ["合肥 周六 天气"]


async def test_external_record_blocks_search_in_later_turns() -> None:
    """读过网页类记录的对话里不能联网，下一轮也不行（它还在上下文里）。"""
    search = FakeWebSearch()
    steps = [
        Step(tool_calls=[call("g", "get_record", {"id": "6"})]),
        Step(text="文章说……"),
        web("w1"),
        Step(text="不能联网"),
    ]
    harness = harness_with_search(steps, search, records=(ARTICLE,))
    cid = await harness.new_conversation()
    await harness.ask("那篇文章讲了什么", cid)
    run = await harness.ask("合肥天气呢", cid)
    assert harness.tool_results(run.started.turn_id) == [
        {"error": "PERMISSION_DENIED", "message": MIXED_REASON}
    ]
    assert search.queries == []
    # 新开一个对话就可以
    fresh = harness_with_search([web("w2"), Step(text="多云")], search, records=(ARTICLE,))
    await fresh.ask("合肥天气呢", await fresh.new_conversation())
    assert len(search.queries) == 1


async def test_repeated_searches_until_per_turn_limit() -> None:
    search = FakeWebSearch()
    steps = [web("w1"), web("w2", "合肥 明天 天气"), web("w3", "合肥 后天"), Step(text="好")]
    harness = harness_with_search(steps, search, max_per_turn=2)
    run = await harness.ask("合肥这几天天气", await harness.new_conversation())
    results = harness.tool_results(run.started.turn_id)
    assert [r.get("count") for r in results[:2]] == [1, 1]
    assert results[2] == {"error": "PERMISSION_DENIED", "message": limit_reason(2)}


def tool_message(meta: dict[str, object]) -> LogMessage:
    return LogMessage(conversation_id=1, turn_id=1, step=1, role=Role.TOOL, text="{}", meta=meta)


def test_context_sources_and_legacy_record_results() -> None:
    assert context_sources([tool_message({"tool": "web_search", "sources": ["external"]})]) == {
        ContentSource.EXTERNAL
    }
    # 加 sources 之前写下的记录工具结果：按既有记录、也可能有外部内容处理
    assert context_sources([tool_message({"tool": "search_records", "ok": True})]) == {
        ContentSource.PRIVATE,
        ContentSource.EXTERNAL,
    }
    assert context_sources([tool_message({"tool": "search_records", "ok": False})]) == set()
    assert context_sources([tool_message({"tool": "list_reminders", "ok": True})]) == set()


def test_web_search_key_setting() -> None:
    assert AssistantSettings(web_search_api_key=None).web_search_key() is None
    assert AssistantSettings(web_search_api_key="  ").web_search_key() is None
    assert AssistantSettings(web_search_api_key=" sk-1 ").web_search_key() == "sk-1"
