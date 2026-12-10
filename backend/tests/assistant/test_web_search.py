"""联网搜索：``web_search`` 工具、提示片段、配置开关。"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from cicada.assistant.app.core import register_web_search
from cicada.assistant.app.kernel.components import AgentComponents
from cicada.assistant.app.kernel.context import LoopSettings
from cicada.assistant.app.kernel.events import ToolStarted
from cicada.assistant.app.ports import PrivacyCheckFailed, WebPage, WebSearchFailed
from cicada.assistant.app.prompts import BASE_PROMPT
from cicada.assistant.app.tools.web import (
    NO_RESULT_HINT,
    RESULT_NOTE,
    WEB_SEARCH_PROMPT,
    markdown_safe_url,
)
from cicada.assistant.domain.privacy import SensitiveItem
from cicada.assistant.module import AssistantSettings
from tests.assistant.fakes import NOW, Harness, ScriptedChatModel, Step, StoredRecord, call

WEATHER = WebPage(
    title="合肥天气预报",
    url="https://www.weather.com.cn/weather/101220101.shtml",
    site="中国天气网",
    content="今天多云，3～12℃，东北风 2 级",
    published_on=date(2026, 12, 7),
)
ARTICLE = StoredRecord("6", "link", "合肥旅游攻略", "包公园、三河古镇", NOW - timedelta(days=2))


@dataclass
class FakeWebSearch:
    pages: list[WebPage] = field(default_factory=lambda: [WEATHER])
    error: str | None = None
    queries: list[tuple[str, int]] = field(default_factory=list)

    async def search(self, query: str, *, count: int) -> list[WebPage]:
        self.queries.append((query, count))
        if self.error is not None:
            raise WebSearchFailed(self.error)
        return list(self.pages)


@dataclass
class FakeJudge:
    """``PrivacyJudge``：返回预设的隐私片段，或者模拟判断失败。"""

    items: list[SensitiveItem] = field(default_factory=list)
    fail: bool = False
    calls: list[str] = field(default_factory=list)

    async def find(self, text: str, conversation_id: int) -> list[SensitiveItem]:
        self.calls.append(text)
        if self.fail:
            raise PrivacyCheckFailed("模型不可用")
        return [i for i in self.items if i.text in text]


def harness_with_search(
    steps: list[Step],
    search: FakeWebSearch,
    *,
    records: tuple[StoredRecord, ...] = (),
    judge: FakeJudge | None = None,
    settings: LoopSettings | None = None,
) -> Harness:
    def extra(components: AgentComponents) -> None:
        register_web_search(components, search=search, privacy=judge or FakeJudge())

    return Harness(ScriptedChatModel(steps), records=records, extra=extra, settings=settings)


def web(call_id: str, query: str = "合肥 今天 天气") -> Step:
    return Step(tool_calls=[call(call_id, "web_search", {"query": query})])


async def test_web_search_result_prompt_and_label() -> None:
    search = FakeWebSearch()
    harness = harness_with_search([web("w1"), Step(text="今天多云")], search)
    run = await harness.ask("查询下合肥天气", await harness.new_conversation())
    assert search.queries == [("合肥 今天 天气", 8)]
    assert ToolStarted("w1", "web_search", "联网搜索：合肥 今天 天气") in run.events
    assert harness.tool_results(run.started.turn_id) == [
        {
            "query": "合肥 今天 天气",
            "results": [
                {
                    "n": 1,
                    "title": "合肥天气预报",
                    "site": "中国天气网",
                    "url": "https://www.weather.com.cn/weather/101220101.shtml",
                    "content": "今天多云，3～12℃，东北风 2 级",
                    "published": "2026-12-07",
                }
            ],
            "count": 1,
            "note": RESULT_NOTE,
        }
    ]
    request = harness.model.requests[0]
    assert request.system == f"{BASE_PROMPT}\n\n{WEB_SEARCH_PROMPT}"
    assert request.tools[-1].name == "web_search"


async def test_without_search_service_tool_is_absent() -> None:
    harness = Harness(ScriptedChatModel([Step(text="我没法联网")]))
    await harness.ask("查询下合肥天气", await harness.new_conversation())
    request = harness.model.requests[0]
    assert "web_search" not in [t.name for t in request.tools]
    assert request.system == BASE_PROMPT


async def test_failure_and_empty_results_are_returned_to_model() -> None:
    failing = FakeWebSearch(
        error="DeepSeek 账户余额不足，联网搜索用不了，请到 DeepSeek 开放平台充值"
    )
    harness = harness_with_search([web("w1"), Step(text="余额不足")], failing)
    run = await harness.ask("查天气", await harness.new_conversation())
    assert harness.tool_results(run.started.turn_id) == [
        {
            "error": "WEB_SEARCH_FAILED",
            "message": "DeepSeek 账户余额不足，联网搜索用不了，请到 DeepSeek 开放平台充值",
        }
    ]
    empty = harness_with_search([web("w1"), Step(text="没搜到")], FakeWebSearch(pages=[]))
    run = await empty.ask("查天气", await empty.new_conversation())
    [result] = empty.tool_results(run.started.turn_id)
    assert (result["count"], result["hint"]) == (0, NO_RESULT_HINT)


async def test_search_after_reading_records_and_parallel_with_reads() -> None:
    """读过记录（包括网页类）之后照样能搜；和只读工具在同一步里并发执行。"""
    search = FakeWebSearch()
    steps = [
        Step(
            tool_calls=[
                call("g", "get_record", {"id": "6"}),
                call("w1", "web_search", {"query": "三河古镇 开放时间"}),
            ]
        ),
        web("w2", "合肥 周末 天气"),
        Step(text="好"),
    ]
    harness = harness_with_search(steps, search, records=(ARTICLE,))
    run = await harness.ask("攻略里的景点周末能去吗", await harness.new_conversation())
    results = harness.tool_results(run.started.turn_id)
    assert [r.get("count") for r in results[1:]] == [1, 1]
    assert [q for q, _ in search.queries] == ["三河古镇 开放时间", "合肥 周末 天气"]


def test_web_search_key_setting() -> None:
    assert AssistantSettings(deepseek_api_key=None).web_search_key() is None
    assert AssistantSettings(deepseek_api_key="  ").web_search_key() is None
    assert AssistantSettings(deepseek_api_key=" sk-1 ").web_search_key() == "sk-1"
    disabled = AssistantSettings(deepseek_api_key="sk-1", web_search_enabled=False)
    assert disabled.web_search_key() is None


def test_urls_are_safe_inside_markdown_links() -> None:
    url = "https://zx.sina.cn/a.html?stype=$(stype),5000wm&q=a b<c>"
    assert (
        markdown_safe_url(url)
        == "https://zx.sina.cn/a.html?stype=$%28stype%29,5000wm&q=a%20b%3Cc%3E"
    )
    assert markdown_safe_url(WEATHER.url) == WEATHER.url
