"""消息映射、请求参数、严格模式检查、能力检查，以及流式增量拼装（录制的 chunk 序列回放）。"""

from typing import Any

import pytest
from openai.types.chat import ChatCompletionChunk

from cicada.platform.llm.checks import MAX_IMAGE_BYTES, check_chat_request
from cicada.platform.llm.errors import CapabilityError
from cicada.platform.llm.openai_completions.mapping import (
    build_params,
    strict_schema_problems,
    to_openai_message,
)
from cicada.platform.llm.openai_completions.stream import (
    StreamAssembler,
    normalize_finish_reason,
    usage_from_openai,
)
from cicada.platform.llm.types import (
    AssistantMessage,
    ChatRequest,
    ImagePart,
    ModelCapabilities,
    ReasoningDelta,
    TextDelta,
    TextPart,
    ToolCall,
    ToolCallReady,
    ToolCallStarted,
    ToolSpec,
    Usage,
    UserMessage,
)
from tests.llm.support import chunk, load, raw_config

ALL_CAPS = ModelCapabilities(chat=True, tools=True, vision=True, thinking=True, json_mode=True)


def feed_all(chunks: list[dict[str, Any]]) -> tuple[StreamAssembler, list[object]]:
    assembler = StreamAssembler()
    events: list[object] = []
    for raw in chunks:
        events += assembler.feed(ChatCompletionChunk.model_validate(raw))
    return assembler, events


# ---------------------------------------------------------------------------
# 映射
# ---------------------------------------------------------------------------


def test_assistant_message_reasoning_passback_on_and_off() -> None:
    message = AssistantMessage(
        content="好的",
        reasoning_content="想一想",
        tool_calls=(ToolCall("c1", "search_records", "{}"),),
    )
    on = to_openai_message(message, reasoning_passback=True)
    off = to_openai_message(message, reasoning_passback=False)
    assert on["reasoning_content"] == "想一想"
    assert "reasoning_content" not in off
    assert on["tool_calls"] == [
        {"id": "c1", "type": "function", "function": {"name": "search_records", "arguments": "{}"}}
    ]


def test_assistant_without_reasoning_has_no_field() -> None:
    result = to_openai_message(AssistantMessage(content="hi"), reasoning_passback=True)
    assert result == {"role": "assistant", "content": "hi"}


def test_image_without_detail() -> None:
    message = UserMessage((ImagePart(b"abc", "image/jpeg"),))
    assert to_openai_message(message, reasoning_passback=False)["content"] == [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,YWJj"}}
    ]


def test_build_params_for_self_hosted_has_no_thinking_fields() -> None:
    raw = raw_config()
    raw["providers"]["local"] = {
        "api": "openai-completions",
        "base_url": "http://vllm:8000/v1",
        "max_tokens_field": "max_completion_tokens",
        "models": {
            "m": {"capabilities": {"chat": True, "tools": True, "vision": True, "json_mode": True}}
        },
    }
    raw["roles"]["fast"] = {"provider": "local", "model": "m", "max_output_tokens": 100}
    config = load(raw)
    params = build_params(
        ChatRequest(messages=(UserMessage("hi"),), max_output_tokens=50),
        config.roles.fast,
        config.providers["local"],
        stream=False,
    )
    assert params == {
        "model": "m",
        "messages": [{"role": "user", "content": "hi"}],
        "max_completion_tokens": 50,
    }


def test_strict_tools_flag() -> None:
    raw = raw_config()
    raw["providers"]["deepseek"]["models"]["deepseek-flash"]["capabilities"]["strict_tools"] = True
    config = load(raw)
    tool = ToolSpec("t", "d", {"type": "object", "properties": {}, "additionalProperties": False})
    params = build_params(
        ChatRequest(messages=(UserMessage("hi"),), tools=(tool,), tool_choice="none"),
        config.roles.agent,
        config.providers["deepseek"],
        stream=True,
    )
    assert params["tools"][0]["function"]["strict"] is True
    assert params["tool_choice"] == "none"


def test_strict_schema_problems() -> None:
    good = {
        "type": "object",
        "properties": {
            "q": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["q", "tags"],
        "additionalProperties": False,
    }
    assert strict_schema_problems(good) == []
    bad = {
        "type": "object",
        "properties": {
            "q": {"type": "string", "maxLength": 10},
            "inner": {"type": "object", "properties": {"x": {"type": "integer"}}},
        },
        "required": ["q"],
    }
    problems = strict_schema_problems(bad)
    assert any("additionalProperties" in p for p in problems)
    assert any("inner" in p and "required" in p for p in problems)
    assert any("maxLength" in p for p in problems)
    assert any("$.inner" in p for p in problems)


# ---------------------------------------------------------------------------
# 能力检查
# ---------------------------------------------------------------------------


def _check(req: ChatRequest, caps: ModelCapabilities = ALL_CAPS) -> None:
    check_chat_request(req, caps, provider="p", model="m")


def test_image_to_non_vision_model_is_rejected() -> None:
    req = ChatRequest(messages=(UserMessage((TextPart("看图"), ImagePart(b"x", "image/png"))),))
    with pytest.raises(CapabilityError, match="图片"):
        _check(req, ModelCapabilities(chat=True))
    _check(req)


def test_oversized_image_is_rejected() -> None:
    big = ImagePart(b"x" * (MAX_IMAGE_BYTES + 1), "image/png")
    with pytest.raises(CapabilityError, match="超过上限"):
        _check(ChatRequest(messages=(UserMessage((big,)),)))


def test_tools_and_json_require_capabilities() -> None:
    tool = ToolSpec("t", "d", {"type": "object"})
    with pytest.raises(CapabilityError, match="工具"):
        _check(
            ChatRequest(messages=(UserMessage("x"),), tools=(tool,)), ModelCapabilities(chat=True)
        )
    with pytest.raises(CapabilityError, match="JSON"):
        _check(
            ChatRequest(messages=(UserMessage("x"),), response_format="json_object"),
            ModelCapabilities(chat=True),
        )
    with pytest.raises(CapabilityError, match="对话"):
        _check(ChatRequest(messages=(UserMessage("x"),)), ModelCapabilities(embedding=True))


def test_strict_tool_schema_is_checked_before_sending() -> None:
    caps = ModelCapabilities(chat=True, tools=True, strict_tools=True)
    tool = ToolSpec("t", "d", {"type": "object", "properties": {"q": {"type": "string"}}})
    with pytest.raises(CapabilityError, match="严格模式"):
        _check(ChatRequest(messages=(UserMessage("x"),), tools=(tool,)), caps)


# ---------------------------------------------------------------------------
# 流式拼装
# ---------------------------------------------------------------------------


def test_text_only() -> None:
    assembler, events = feed_all(
        [
            chunk({"role": "assistant", "content": ""}),
            chunk({"content": "你"}),
            chunk({"content": "好"}, finish_reason="stop"),
        ]
    )
    assert events == [TextDelta("你"), TextDelta("好")]
    message, ready = assembler.finish()
    assert message == AssistantMessage(content="你好")
    assert ready == []
    assert normalize_finish_reason(assembler.finish_reason) == "stop"


def test_reasoning_then_text() -> None:
    assembler, events = feed_all(
        [
            chunk({"reasoning_content": "想"}),
            chunk({"reasoning_content": "好了"}),
            chunk({"content": "答"}),
        ]
    )
    assert events == [ReasoningDelta("想"), ReasoningDelta("好了"), TextDelta("答")]
    message, _ = assembler.finish()
    assert message.reasoning_content == "想好了"


def test_tool_call_without_arguments_gets_empty_object() -> None:
    assembler, events = feed_all(
        [
            chunk(
                {
                    "tool_calls": [
                        {"index": 0, "id": "c", "type": "function", "function": {"name": "now"}}
                    ]
                }
            ),
            chunk({}, finish_reason="tool_calls"),
        ]
    )
    assert events == [ToolCallStarted(0, "c", "now")]
    _, ready = assembler.finish()
    assert ready == [ToolCallReady(ToolCall("c", "now", "{}"))]


def test_missing_index_is_merged_by_id_then_by_order() -> None:
    assembler = StreamAssembler()

    class Fn:
        def __init__(self, name: str | None, arguments: str | None) -> None:
            self.name = name
            self.arguments = arguments

    class Tc:
        def __init__(self, call_id: str | None, name: str | None, arguments: str | None) -> None:
            self.index = None
            self.id = call_id
            self.function = Fn(name, arguments)

    class Delta:
        def __init__(self, calls: list[Tc]) -> None:
            self.content = None
            self.tool_calls = calls
            self.model_extra: dict[str, Any] = {}

    class Choice:
        def __init__(self, calls: list[Tc]) -> None:
            self.delta = Delta(calls)
            self.finish_reason = None

    class Chunk:
        def __init__(self, calls: list[Tc]) -> None:
            self.choices = [Choice(calls)]
            self.usage = None

    assembler.feed(Chunk([Tc("a", "search", '{"q":')]))
    assembler.feed(Chunk([Tc(None, None, '"x"}')]))
    assembler.feed(Chunk([Tc("b", "list", "{}")]))
    _, ready = assembler.finish()
    assert [r.call for r in ready] == [
        ToolCall("a", "search", '{"q":"x"}'),
        ToolCall("b", "list", "{}"),
    ]


def test_usage_on_last_chunk_and_finish_reasons() -> None:
    assembler, _ = feed_all(
        [
            chunk({"content": "x"}, finish_reason="length"),
            chunk(
                choices=False,
                usage={"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13},
            ),
        ]
    )
    assert usage_from_openai(assembler.raw_usage) == Usage(
        input_tokens=9, cache_hit_tokens=None, output_tokens=4, reasoning_tokens=None
    )
    assert normalize_finish_reason("length") == "length"
    assert normalize_finish_reason("content_filter") == "content_filter"
    assert normalize_finish_reason("weird") == "other"
    assert normalize_finish_reason(None) == "other"


def test_usage_uses_cached_tokens_when_deepseek_field_missing() -> None:
    raw = ChatCompletionChunk.model_validate(
        chunk(
            choices=False,
            usage={
                "prompt_tokens": 100,
                "completion_tokens": 10,
                "total_tokens": 110,
                "prompt_tokens_details": {"cached_tokens": 40},
            },
        )
    ).usage
    assert usage_from_openai(raw).cache_hit_tokens == 40
    assert usage_from_openai(None) == Usage()
