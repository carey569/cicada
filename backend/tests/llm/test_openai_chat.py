"""openai-completions 对话适配器（respx 模拟 DeepSeek）：请求参数、思考、流式拼装、重试、错误映射、记账。"""

from collections.abc import AsyncIterator
from contextlib import aclosing
from decimal import Decimal

import httpx
import pytest
import respx

from cicada.platform.llm.errors import (
    BadRequestError,
    ContentRefusedError,
    ModelNotFoundError,
    OutputTruncatedError,
    ProviderAuthError,
    ProviderUnavailableError,
    RateLimitedError,
)
from cicada.platform.llm.types import (
    AssistantMessage,
    CallContext,
    ChatEvent,
    ChatRequest,
    Completed,
    ImagePart,
    ReasoningDelta,
    SystemMessage,
    TextDelta,
    TextPart,
    ToolCall,
    ToolCallReady,
    ToolCallStarted,
    ToolMessage,
    ToolSpec,
    UserMessage,
)
from cicada.platform.llm.usage import InMemoryUsageRecorder
from tests.fakes import FakeClock
from tests.llm.support import (
    DEEPSEEK,
    OFF_PEAK_TIME,
    BrokenStream,
    SleepRecorder,
    chunk,
    completion,
    make_router,
    request_json,
    sse_body,
    sse_response,
)

CHAT_URL = f"{DEEPSEEK}/chat/completions"
CTX = CallContext(purpose="assistant.step", conversation_id=7, turn_id=9, step=1)
SEARCH_TOOL = ToolSpec(
    name="search_records",
    description="检索记录",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}},
)


def ask(text: str = "上周跑了几次步？") -> ChatRequest:
    return ChatRequest(messages=(SystemMessage("你是助手"), UserMessage(text)))


async def collect(stream: AsyncIterator[ChatEvent]) -> list[ChatEvent]:
    return [event async for event in stream]


async def drain_into(stream: AsyncIterator[ChatEvent], received: list[ChatEvent]) -> None:
    async for event in stream:
        received.append(event)


# ---------------------------------------------------------------------------
# 请求参数
# ---------------------------------------------------------------------------


async def test_thinking_role_sends_thinking_and_effort_and_passes_back_reasoning() -> None:
    router = make_router()
    history = ChatRequest(
        messages=(
            SystemMessage("你是助手"),
            UserMessage("上周跑了几次步？"),
            AssistantMessage(
                content=None,
                reasoning_content="先检索跑步记录",
                tool_calls=(ToolCall("call_1", "search_records", '{"query":"跑步"}'),),
            ),
            ToolMessage("call_1", '[{"id": "12", "title": "晨跑"}]'),
        ),
        tools=(SEARCH_TOOL,),
    )
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            return_value=httpx.Response(200, json=completion("跑了 3 次 [#12]", reasoning="数一下"))
        )
        result = await router.chat("agent").complete(history, CTX)
    body = request_json(route.calls.last.request)
    assert body["model"] == "deepseek-flash"
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"
    assert body["max_tokens"] == 8192
    assert body["tool_choice"] == "auto"
    assert body["tools"][0]["function"]["name"] == "search_records"
    assert "strict" not in body["tools"][0]["function"]
    assert "temperature" not in body
    assistant = body["messages"][2]
    assert assistant["reasoning_content"] == "先检索跑步记录"
    assert assistant["content"] == ""
    assert assistant["tool_calls"][0]["function"]["arguments"] == '{"query":"跑步"}'
    assert body["messages"][3] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": '[{"id": "12", "title": "晨跑"}]',
    }
    assert route.calls.last.request.headers["authorization"] == "Bearer sk-deepseek-test"
    assert result.message.content == "跑了 3 次 [#12]"
    assert result.message.reasoning_content == "数一下"
    await router.aclose()


async def test_non_thinking_role_disables_thinking_and_sends_images() -> None:
    router = make_router()
    req = ChatRequest(
        messages=(
            UserMessage((TextPart("图里写了什么"), ImagePart(b"\x89PNG", "image/png", "low"))),
        ),
        response_format="json_object",
    )
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(return_value=httpx.Response(200, json=completion("{}")))
        await router.chat("vision").complete(req, CTX)
    body = request_json(route.calls.last.request)
    assert body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][0]["content"] == [
        {"type": "text", "text": "图里写了什么"},
        {
            "type": "image_url",
            "image_url": {"url": "data:image/png;base64,iVBORw==", "detail": "low"},
        },
    ]
    await router.aclose()


# ---------------------------------------------------------------------------
# 非流式：结果、记账
# ---------------------------------------------------------------------------


async def test_complete_records_usage_cost_and_request_ids() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(
            return_value=httpx.Response(
                200,
                json=completion(
                    "好",
                    usage={
                        "prompt_tokens": 1000,
                        "completion_tokens": 200,
                        "total_tokens": 1200,
                        "prompt_cache_hit_tokens": 800,
                        "completion_tokens_details": {"reasoning_tokens": 50},
                    },
                ),
                headers={"x-request-id": "ds-req-1"},
            )
        )
        result = await router.chat("fast").complete(ask(), CTX)
    assert result.usage.cache_hit_tokens == 800
    assert result.usage.reasoning_tokens == 50
    assert result.provider_request_id == "ds-req-1"
    (call,) = recorder.calls
    assert call.kind == "chat"
    assert call.role == "fast"
    assert call.purpose == "assistant.step"
    assert (call.conversation_id, call.turn_id, call.step) == (7, 9, 1)
    assert call.status == "ok"
    assert call.peak is True
    # 高峰：800×0.04 + 200×2 + 200×8 = 2032 / 1e6
    assert call.cost_cny == Decimal("0.002032")
    assert call.provider_request_id == "ds-req-1"
    assert call.finish_reason == "stop"
    assert router.health.get("fast").status == "ok"
    await router.aclose()


async def test_complete_off_peak_price() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder, clock=FakeClock(OFF_PEAK_TIME))
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(return_value=httpx.Response(200, json=completion("好")))
        await router.chat("fast").complete(ask(), CTX)
    assert recorder.calls[0].peak is False
    # 非高峰：800×0.02 + 200×1 + 200×4 = 1016 / 1e6
    assert recorder.calls[0].cost_cny == Decimal("0.001016")
    await router.aclose()


async def test_complete_length_raises_truncated_but_is_billed() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(
            return_value=httpx.Response(200, json=completion("很长", finish_reason="length"))
        )
        with pytest.raises(OutputTruncatedError):
            await router.chat("fast").complete(ask(), CTX)
    assert recorder.calls[0].status == "ok"
    assert recorder.calls[0].finish_reason == "length"
    await router.aclose()


async def test_content_filter_raises_refused() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(
            return_value=httpx.Response(200, json=completion("", finish_reason="content_filter"))
        )
        with pytest.raises(ContentRefusedError):
            await router.chat("fast").complete(ask(), CTX)
    await router.aclose()


async def test_tool_calls_in_non_stream_response() -> None:
    router = make_router()
    tool_calls = [
        {
            "id": "call_9",
            "type": "function",
            "function": {"name": "search_records", "arguments": '{"query":"跑步"}'},
        }
    ]
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(
            return_value=httpx.Response(
                200, json=completion(None, tool_calls=tool_calls, finish_reason="tool_calls")
            )
        )
        req = ChatRequest(messages=ask().messages, tools=(SEARCH_TOOL,))
        result = await router.chat("agent").complete(req, CTX)
    assert result.finish_reason == "tool_calls"
    assert result.message.content is None
    assert result.message.tool_calls == (ToolCall("call_9", "search_records", '{"query":"跑步"}'),)
    await router.aclose()


async def test_unknown_finish_reason_without_output_is_unavailable() -> None:
    router = make_router(sleep=SleepRecorder())
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            return_value=httpx.Response(200, json=completion("", finish_reason="insufficient"))
        )
        with pytest.raises(ProviderUnavailableError):
            await router.chat("fast").complete(ask(), CTX)
    assert route.call_count == 3  # 可重试：1 + max_retries(2)
    await router.aclose()


# ---------------------------------------------------------------------------
# 流式
# ---------------------------------------------------------------------------


async def test_stream_assembles_reasoning_text_and_parallel_tool_calls() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    chunks = [
        chunk({"role": "assistant", "content": ""}),
        chunk({"reasoning_content": "需要"}),
        chunk({"reasoning_content": "查两类记录"}),
        chunk({"content": "我查一下"}),
        chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_a",
                        "type": "function",
                        "function": {"name": "search_records", "arguments": ""},
                    }
                ]
            }
        ),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"query":'}}]}),
        chunk(
            {
                "tool_calls": [
                    {
                        "index": 1,
                        "id": "call_b",
                        "type": "function",
                        "function": {"name": "list_reminders", "arguments": "{}"},
                    }
                ]
            }
        ),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"跑步"}'}}]}),
        chunk({}, finish_reason="tool_calls"),
        chunk(
            choices=False,
            usage={
                "prompt_tokens": 100,
                "completion_tokens": 30,
                "total_tokens": 130,
                "prompt_cache_hit_tokens": 64,
            },
        ),
    ]
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            return_value=sse_response(chunks, **{"x-request-id": "ds-stream-1"})
        )
        req = ChatRequest(messages=ask().messages, tools=(SEARCH_TOOL,))
        events = await collect(router.chat("agent").stream(req, CTX))
    body = request_json(route.calls.last.request)
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert events[:3] == [
        ReasoningDelta("需要"),
        ReasoningDelta("查两类记录"),
        TextDelta("我查一下"),
    ]
    assert events[3] == ToolCallStarted(0, "call_a", "search_records")
    assert events[4] == ToolCallStarted(1, "call_b", "list_reminders")
    assert events[5] == ToolCallReady(ToolCall("call_a", "search_records", '{"query":"跑步"}'))
    assert events[6] == ToolCallReady(ToolCall("call_b", "list_reminders", "{}"))
    done = events[7]
    assert isinstance(done, Completed)
    result = done.result
    assert result.finish_reason == "tool_calls"
    assert result.message.content == "我查一下"
    assert result.message.reasoning_content == "需要查两类记录"
    assert len(result.message.tool_calls) == 2
    assert result.usage.input_tokens == 100
    assert result.usage.cache_hit_tokens == 64
    assert result.provider_request_id == "ds-stream-1"
    (call,) = recorder.calls
    assert call.status == "ok"
    assert call.ttft_ms is not None
    assert call.input_tokens == 100
    assert call.provider_request_id == "ds-stream-1"
    await router.aclose()


async def test_stream_length_completes_without_error() -> None:
    router = make_router()
    chunks = [chunk({"content": "很长的回答"}), chunk({}, finish_reason="length")]
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(return_value=sse_response(chunks))
        events = await collect(router.chat("agent").stream(ask(), CTX))
    done = events[-1]
    assert isinstance(done, Completed)
    assert done.result.finish_reason == "length"
    await router.aclose()


async def test_stream_retries_before_first_chunk() -> None:
    sleep = SleepRecorder()
    router = make_router(sleep=sleep)
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            side_effect=[
                httpx.Response(503, json={"error": {"message": "busy"}}),
                httpx.ConnectError("连不上"),
                sse_response([chunk({"content": "好"}, finish_reason="stop")]),
            ]
        )
        events = await collect(router.chat("agent").stream(ask(), CTX))
    assert route.call_count == 3
    assert sleep.delays == [0.5, 1.0]
    assert isinstance(events[-1], Completed)
    await router.aclose()


async def test_stream_error_after_events_is_not_retried() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    first = sse_body([chunk({"content": "说到一半"})], done=False)
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            return_value=httpx.Response(
                200, stream=BrokenStream(first), headers={"content-type": "text/event-stream"}
            )
        )
        received: list[ChatEvent] = []
        with pytest.raises(ProviderUnavailableError):
            await drain_into(router.chat("agent").stream(ask(), CTX), received)
    assert route.call_count == 1
    assert received == [TextDelta("说到一半")]
    assert recorder.calls[0].status == "error"
    assert recorder.calls[0].error_code == "ProviderUnavailableError"
    assert router.health.get("agent").status == "unreachable"
    await router.aclose()


async def test_stream_closed_early_is_recorded_as_cancelled() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    chunks = [chunk({"content": "一"}), chunk({"content": "二"}), chunk({}, finish_reason="stop")]
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(return_value=sse_response(chunks))
        async with aclosing(router.chat("agent").stream(ask(), CTX)) as stream:
            async for event in stream:
                assert event == TextDelta("一")
                break
    await router.aclose()  # 等后台记账写完
    (call,) = recorder.calls
    assert call.status == "error"
    assert call.error_code == "CANCELLED"
    assert call.input_tokens is None


async def test_stream_stopping_right_after_completed_is_not_cancelled() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(
            return_value=sse_response([chunk({"content": "好"}, finish_reason="stop")])
        )
        async with aclosing(router.chat("agent").stream(ask(), CTX)) as stream:
            async for event in stream:
                if isinstance(event, Completed):
                    break
    await router.aclose()
    assert [c.status for c in recorder.calls] == ["ok"]


# ---------------------------------------------------------------------------
# 重试与错误映射
# ---------------------------------------------------------------------------


async def test_503_twice_then_success() -> None:
    sleep = SleepRecorder()
    recorder = InMemoryUsageRecorder()
    router = make_router(sleep=sleep, recorder=recorder)
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            side_effect=[
                httpx.Response(503),
                httpx.Response(502),
                httpx.Response(200, json=completion("好")),
            ]
        )
        result = await router.chat("fast").complete(ask(), CTX)
    assert result.message.content == "好"
    assert route.call_count == 3
    assert sleep.delays == [0.5, 1.0]
    assert [c.status for c in recorder.calls] == ["ok"]
    await router.aclose()


async def test_429_uses_retry_after_capped_at_30_seconds() -> None:
    sleep = SleepRecorder()
    router = make_router(sleep=sleep)
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(
            side_effect=[
                httpx.Response(429, headers={"retry-after": "3"}),
                httpx.Response(429, headers={"retry-after": "120"}),
                httpx.Response(200, json=completion("好")),
            ]
        )
        await router.chat("fast").complete(ask(), CTX)
    assert sleep.delays == [3.0, 30.0]
    await router.aclose()


async def test_429_exhausted_raises_rate_limited() -> None:
    router = make_router()
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(return_value=httpx.Response(429))
        with pytest.raises(RateLimitedError) as info:
            await router.chat("fast").complete(ask(), CTX)
    assert route.call_count == 3
    assert info.value.retryable is True
    await router.aclose()


@pytest.mark.parametrize(
    ("status", "error_type", "health"),
    [
        (400, BadRequestError, "unchecked"),
        (422, BadRequestError, "unchecked"),
        (401, ProviderAuthError, "auth_failed"),
        (402, ProviderAuthError, "auth_failed"),
        (403, ProviderAuthError, "auth_failed"),
        (404, ModelNotFoundError, "model_missing"),
    ],
)
async def test_client_errors_are_not_retried(
    status: int, error_type: type[Exception], health: str
) -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            return_value=httpx.Response(
                status,
                json={"error": {"message": "nope"}},
                headers={"x-request-id": "ds-err"},
            )
        )
        with pytest.raises(error_type) as info:
            await router.chat("fast").complete(ask(), CTX)
    assert route.call_count == 1
    assert getattr(info.value, "status", None) == status
    assert getattr(info.value, "retryable", None) is False
    (call,) = recorder.calls
    assert call.status == "error"
    assert call.error_code == error_type.__name__
    assert call.provider_request_id == "ds-err"
    assert call.cost_cny == Decimal(0)
    assert router.health.get("fast").status == health
    await router.aclose()


async def test_timeout_is_retried_then_unavailable() -> None:
    sleep = SleepRecorder()
    router = make_router(sleep=sleep)
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(side_effect=httpx.ReadTimeout("慢"))
        with pytest.raises(ProviderUnavailableError, match="超时"):
            await router.chat("fast").complete(ask(), CTX)
    assert route.call_count == 3
    assert len(sleep.delays) == 2
    await router.aclose()


async def test_list_models() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.get(f"{DEEPSEEK}/models").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": "deepseek-flash", "object": "model", "owned_by": "deepseek"},
                        {"id": "deepseek-v4-pro", "object": "model", "owned_by": "deepseek"},
                    ],
                },
            )
        )
        models = await router.chat_provider("agent").list_models()
    assert models == ["deepseek-flash", "deepseek-v4-pro"]
    await router.aclose()
