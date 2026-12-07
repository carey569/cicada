"""结构化输出：json_object + schema 提示 + 校验 + 重试一次（respx 模拟 DeepSeek）。"""

import json

import httpx
import pytest
import respx
from pydantic import BaseModel, Field

from cicada.platform.llm.errors import CapabilityError, StructuredOutputError
from cicada.platform.llm.structured import example_json, json_instructions, sample_instance
from cicada.platform.llm.types import CallContext, ChatRequest, SystemMessage, UserMessage
from cicada.platform.llm.usage import InMemoryUsageRecorder
from tests.llm.support import DEEPSEEK, completion, load, make_router, raw_config, request_json

CHAT_URL = f"{DEEPSEEK}/chat/completions"
CTX = CallContext(purpose="records.enrich", subject_type="record", subject_id="12")


class Enrich(BaseModel):
    title: str = Field(max_length=30)
    summary: str
    tags: list[str]
    importance: int = Field(ge=1, le=5)

    @classmethod
    def json_example(cls) -> "Enrich":
        return cls(title="晨跑 5 公里", summary="早上跑了 5 公里", tags=["运动"], importance=2)


GOOD = {"title": "晨跑", "summary": "跑了 5 公里", "tags": ["运动"], "importance": 2}


def req() -> ChatRequest:
    return ChatRequest(messages=(SystemMessage("你负责整理记录。"), UserMessage("今天晨跑 5 公里")))


async def test_valid_first_time() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            return_value=httpx.Response(200, json=completion(json.dumps(GOOD)))
        )
        result = await router.chat("fast").structured(req(), Enrich, CTX)
    assert result == Enrich.model_validate(GOOD)
    body = request_json(route.calls.last.request)
    assert body["response_format"] == {"type": "json_object"}
    system = body["messages"][0]["content"]
    assert system.startswith("你负责整理记录。")
    assert "JSON" in system
    assert '"importance"' in system  # schema
    assert "晨跑 5 公里" in system  # json_example()
    assert "tools" not in body
    assert len(recorder.calls) == 1
    assert recorder.calls[0].subject_id == "12"
    await router.aclose()


@pytest.mark.parametrize(
    "first",
    ["", "   \n", "不是 JSON", json.dumps({**GOOD, "importance": 9})],
    ids=["empty", "blank", "syntax", "schema"],
)
async def test_retry_once_after_bad_output(first: str) -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            side_effect=[
                httpx.Response(200, json=completion(first)),
                httpx.Response(200, json=completion(json.dumps(GOOD))),
            ]
        )
        result = await router.chat("fast").structured(req(), Enrich, CTX)
    assert result.importance == 2
    assert route.call_count == 2
    retry_body = request_json(route.calls[1].request)
    previous, correction = retry_body["messages"][-2:]
    assert previous["role"] == "assistant"
    assert previous["content"] == (first if first.strip() else "（空）")
    assert correction["role"] == "user"
    assert correction["content"].startswith("上次的输出不合格：")
    assert correction["content"].endswith("只输出修正后的 JSON 对象。")
    assert len(recorder.calls) == 2  # 两次调用都记账
    await router.aclose()


async def test_truncated_output_is_retried() -> None:
    router = make_router()
    with respx.mock() as mock:
        route = mock.post(CHAT_URL).mock(
            side_effect=[
                httpx.Response(200, json=completion('{"title": "晨', finish_reason="length")),
                httpx.Response(200, json=completion(json.dumps(GOOD))),
            ]
        )
        await router.chat("fast").structured(req(), Enrich, CTX)
    assert route.call_count == 2
    assert "截断" in request_json(route.calls[1].request)["messages"][-1]["content"]
    await router.aclose()


async def test_two_bad_outputs_raise_structured_error() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        mock.post(CHAT_URL).mock(return_value=httpx.Response(200, json=completion("{}")))
        with pytest.raises(StructuredOutputError) as info:
            await router.chat("fast").structured(req(), Enrich, CTX)
    assert info.value.raw == "{}"
    assert "title" in info.value.errors
    assert info.value.retryable is False
    assert [c.status for c in recorder.calls] == ["ok", "ok"]
    await router.aclose()


async def test_model_without_json_mode_is_rejected_before_sending() -> None:
    raw = raw_config()
    raw["providers"]["deepseek"]["models"]["plain"] = {"capabilities": {"chat": True}}
    raw["roles"]["reflect"] = {"provider": "deepseek", "model": "plain"}
    recorder = InMemoryUsageRecorder()
    router = make_router(load(raw), recorder=recorder)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(CHAT_URL)
        with pytest.raises(CapabilityError, match="JSON"):
            await router.chat("reflect").structured(req(), Enrich, CTX)
    assert route.call_count == 0
    assert recorder.calls == []
    await router.aclose()


def test_instructions_without_json_example_use_generated_sample() -> None:
    class Plain(BaseModel):
        title: str
        done: bool

    text = json_instructions(Plain)
    assert "只输出一个 JSON 对象" in text
    assert "示例：" in text
    assert json.loads(example_json(Plain) or "") == {"title": "（模拟）", "done": False}


def test_system_message_is_inserted_when_missing() -> None:
    from cicada.platform.llm.structured import with_json_instructions

    request = with_json_instructions(ChatRequest(messages=(UserMessage("hi"),)), Enrich)
    assert isinstance(request.messages[0], SystemMessage)
    assert request.response_format == "json_object"
    assert request.tool_choice == "none"


def test_sample_instance_respects_constraints() -> None:
    sample = sample_instance(Enrich, "今天晨跑五公里，感觉很好，配速六分钟，" * 3)
    assert len(sample.title) <= 20
    assert sample.summary.startswith("今天晨跑五公里")
    assert sample.tags == []
    assert sample.importance == 1
