"""``openai-chat-audio``（respx 模拟火山方舟）：请求格式、关闭思考、按 token 记账、时长补齐、错误映射、
无语音和说明文字的处理、输入检查。"""

import base64
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx

from cicada.platform.llm.config import AsrRoleConfig
from cicada.platform.llm.errors import (
    AudioFormatError,
    AudioInputError,
    BadRequestError,
    OutputTruncatedError,
    ProviderAuthError,
)
from cicada.platform.llm.openai_chat_audio import (
    NO_SPEECH_MARKER,
    clean_transcript,
    transcription_prompt,
)
from cicada.platform.llm.types import AudioInputSpec, CallContext
from cicada.platform.llm.usage import InMemoryUsageRecorder
from tests.llm.support import (
    ARK,
    ARK_MODEL,
    SleepRecorder,
    ark_raw_config,
    completion,
    load,
    make_router,
    request_json,
)

URL = f"{ARK}/chat/completions"
CTX = CallContext(purpose="records.transcribe", subject_type="record", subject_id="5")
MP3 = b"ID3" + b"\xff\xf3" * 40
USAGE = {
    "prompt_tokens": 80,
    "completion_tokens": 12,
    "total_tokens": 92,
    "prompt_tokens_details": {"audio_tokens": 25, "cached_tokens": 0},
}


def ark_response(
    content: str | None = "明天下午3点提醒我给妈妈打电话。",
    *,
    finish_reason: str = "stop",
    request_id: str | None = "ark-req-1",
) -> httpx.Response:
    body = completion(content, finish_reason=finish_reason, usage=USAGE)
    body["id"] = "0217-ark-completion"
    body["model"] = ARK_MODEL
    headers = {"x-request-id": request_id} if request_id else {}
    return httpx.Response(200, json=body, headers=headers)


def ark_error(status: int, message: str, code: str = "InvalidParameter") -> httpx.Response:
    body: dict[str, Any] = {"error": {"code": code, "message": message, "type": "BadRequest"}}
    return httpx.Response(status, json=body, headers={"x-request-id": "ark-err-1"})


def ark_router(recorder: InMemoryUsageRecorder | None = None, **asr_spec: Any):  # type: ignore[no-untyped-def]
    return make_router(load(ark_raw_config(**asr_spec)), recorder=recorder)


async def test_success_request_format_and_token_billing() -> None:
    recorder = InMemoryUsageRecorder()
    router = ark_router(recorder)
    with respx.mock() as mock:
        route = mock.post(URL).mock(return_value=ark_response())
        transcript = await router.asr().transcribe(MP3, "mp3", CTX, duration_ms=2500)
    assert transcript.text == "明天下午3点提醒我给妈妈打电话。"
    assert transcript.duration_ms == 2500  # 方舟不返回时长：用调用方给的
    assert transcript.utterances == ()
    assert transcript.provider_log_id == "ark-req-1"
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer ark-test-key"
    body = request_json(request)
    assert body["model"] == ARK_MODEL
    assert body["thinking"] == {"type": "disabled"}
    assert "stream" not in body
    (message,) = body["messages"]
    assert message["role"] == "user"
    audio_part, text_part = message["content"]
    assert audio_part["type"] == "input_audio"
    assert audio_part["input_audio"]["format"] == "mp3"
    assert base64.b64decode(audio_part["input_audio"]["data"]) == MP3
    assert text_part["type"] == "text"
    assert "逐字转写" in text_part["text"]
    assert NO_SPEECH_MARKER in text_part["text"]
    (call,) = recorder.calls
    assert (call.kind, call.role, call.status) == ("asr", "asr", "ok")
    assert (call.input_tokens, call.output_tokens, call.audio_ms) == (80, 12, 2500)
    assert call.cost_cny == Decimal("0.000040")  # (80 × 0.2 + 12 × 2) / 1,000,000
    assert call.provider_request_id == "ark-req-1"
    assert router.health.get("asr").status == "ok"
    await router.aclose()


async def test_wav_and_request_id_fallback_without_duration() -> None:
    recorder = InMemoryUsageRecorder()
    router = ark_router(recorder)
    with respx.mock() as mock:
        route = mock.post(URL).mock(return_value=ark_response(request_id=None))
        transcript = await router.asr().transcribe(b"RIFF" + b"\x00" * 40, "wav", CTX)
    assert request_json(route.calls.last.request)["messages"][0]["content"][0]["input_audio"][
        "format"
    ] == ("wav")
    assert transcript.duration_ms == 0
    assert transcript.provider_log_id == "0217-ark-completion"
    assert recorder.calls[0].audio_ms is None
    await router.aclose()


def test_input_spec_comes_from_config() -> None:
    router = ark_router()
    assert router.asr().input_spec == AudioInputSpec(
        formats=("mp3", "wav"), max_seconds=1200, max_bytes=1000, segment_seconds=300
    )


async def test_auth_error_is_not_retried() -> None:
    recorder = InMemoryUsageRecorder()
    router = ark_router(recorder)
    with respx.mock() as mock:
        route = mock.post(URL).mock(
            return_value=ark_error(401, "the API key is invalid", "AuthenticationError")
        )
        with pytest.raises(ProviderAuthError) as info:
            await router.asr().transcribe(MP3, "mp3", CTX)
    assert route.call_count == 1
    assert info.value.provider_request_id == "ark-err-1"
    assert router.health.get("asr").status == "auth_failed"
    assert recorder.calls[0].status == "error"
    assert recorder.calls[0].error_code == "ProviderAuthError"
    await router.aclose()


async def test_unsupported_audio_format_from_server() -> None:
    router = ark_router()
    with respx.mock() as mock:
        route = mock.post(URL).mock(
            return_value=ark_error(400, "audio format 'ogg' is not supported by this model")
        )
        with pytest.raises(AudioFormatError) as info:
            await router.asr().transcribe(MP3, "mp3", CTX)
    assert route.call_count == 1
    assert info.value.retryable is False
    assert info.value.status == 400
    await router.aclose()


async def test_other_bad_request_stays_bad_request() -> None:
    router = ark_router()
    with respx.mock() as mock:
        mock.post(URL).mock(return_value=ark_error(400, "model is not available"))
        with pytest.raises(BadRequestError) as info:
            await router.asr().transcribe(MP3, "mp3", CTX)
    assert not isinstance(info.value, AudioFormatError)
    await router.aclose()


async def test_server_error_is_retried() -> None:
    sleep = SleepRecorder()
    router = make_router(load(ark_raw_config()), sleep=sleep)
    with respx.mock() as mock:
        route = mock.post(URL).mock(
            side_effect=[ark_error(503, "busy", "ServiceUnavailable"), ark_response()]
        )
        transcript = await router.asr().transcribe(MP3, "mp3", CTX)
    assert route.call_count == 2
    assert sleep.delays == [0.5]
    assert transcript.text.startswith("明天")
    await router.aclose()


@pytest.mark.parametrize(
    "content", [NO_SPEECH_MARKER, "［无语音］", "", None, "音频中没有检测到任何语音。"]
)
async def test_no_speech_returns_empty_text_and_still_bills(content: str | None) -> None:
    recorder = InMemoryUsageRecorder()
    router = ark_router(recorder)
    with respx.mock() as mock:
        mock.post(URL).mock(return_value=ark_response(content))
        transcript = await router.asr().transcribe(MP3, "mp3", CTX, duration_ms=3000)
    assert transcript.text == ""
    assert recorder.calls[0].status == "ok"
    assert recorder.calls[0].cost_cny > 0
    await router.aclose()


async def test_truncated_output_fails() -> None:
    router = ark_router()
    with respx.mock() as mock:
        mock.post(URL).mock(return_value=ark_response("很长的一段", finish_reason="length"))
        with pytest.raises(OutputTruncatedError):
            await router.asr().transcribe(MP3, "mp3", CTX)
    await router.aclose()


@pytest.mark.parametrize(
    ("audio", "fmt", "duration_ms", "error_type"),
    [
        (b"", "mp3", None, AudioInputError),
        (b"x" * 2000, "mp3", None, AudioInputError),  # max_bytes = 1000
        (MP3, "mp3", 1_200_001, AudioInputError),  # max_seconds = 1200
        (MP3, "ogg_opus", None, AudioFormatError),  # 方舟不支持 ogg
    ],
)
async def test_input_checks_happen_before_request(
    audio: bytes, fmt: str, duration_ms: int | None, error_type: type[Exception]
) -> None:
    recorder = InMemoryUsageRecorder()
    router = ark_router(recorder)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(URL)
        with pytest.raises(error_type):
            await router.asr().transcribe(audio, fmt, CTX, duration_ms=duration_ms)  # type: ignore[arg-type]
    assert route.call_count == 0
    assert recorder.calls == []
    await router.aclose()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("明天下午三点开会。", "明天下午三点开会。"),
        ("  转写结果：明天下午三点开会。\n", "明天下午三点开会。"),
        ("“明天下午三点开会。”", "明天下午三点开会。"),
        ("[无语音]", ""),
        ("[无语音]（音频里只有背景噪声）", ""),
        ("（静音）", ""),
        ("抱歉，这段音频没有可识别的语音内容。", ""),
        ("No speech detected in the audio.", ""),
        ("把手机调成静音，明天早上八点叫我。", "把手机调成静音，明天早上八点叫我。"),
        ("我觉得没有必要再开会了", "我觉得没有必要再开会了"),
        ("今天的会议" * 10 + "没有检测到语音的问题", "今天的会议" * 10 + "没有检测到语音的问题"),
    ],
)
def test_clean_transcript(raw: str, expected: str) -> None:
    assert clean_transcript(raw) == expected


def test_prompt_follows_role_switches() -> None:
    full = transcription_prompt(AsrRoleConfig(provider="ark", model=ARK_MODEL))
    assert "标点" in full
    assert "阿拉伯数字" in full
    bare = transcription_prompt(
        AsrRoleConfig(provider="ark", model=ARK_MODEL, enable_itn=False, enable_punc=False)
    )
    assert "标点" not in bare
    assert "阿拉伯数字" not in bare
    assert NO_SPEECH_MARKER in bare
