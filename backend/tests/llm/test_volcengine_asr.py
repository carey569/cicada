"""火山引擎极速版语音识别（respx 模拟）：请求头和请求体、状态码处理、X-Tt-Logid、输入检查、记账。"""

import base64
import uuid
from decimal import Decimal

import httpx
import pytest
import respx

from cicada.platform.llm.errors import (
    AudioFormatError,
    AudioInputError,
    BadRequestError,
    ProviderAuthError,
    ProviderUnavailableError,
)
from cicada.platform.llm.types import CallContext, Transcript, Utterance
from cicada.platform.llm.usage import InMemoryUsageRecorder
from tests.llm.support import VOLC_URL, SleepRecorder, load, make_router, raw_config, request_json

CTX = CallContext(purpose="records.transcribe", subject_type="record", subject_id="5")
AUDIO = b"OggS" + b"\x00" * 60

OK_BODY = {
    "audio_info": {"duration": 2499},
    "result": {
        "additions": {"duration": "2499"},
        "text": "明天早上九点提醒我开会。",
        "utterances": [
            {
                "start_time": 0,
                "end_time": 1705,
                "text": "明天早上九点",
                "words": [{"start_time": 0, "end_time": 300, "text": "明"}],
            },
            {"start_time": 1705, "end_time": 2499, "text": "提醒我开会。"},
        ],
    },
}


def volc_response(code: str, body: object = None, *, http_status: int = 200) -> httpx.Response:
    return httpx.Response(
        http_status,
        json=body if body is not None else {},
        headers={"X-Api-Status-Code": code, "X-Api-Message": "msg", "X-Tt-Logid": "logid-123"},
    )


async def test_success_parses_text_utterances_and_bills_audio() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        route = mock.post(VOLC_URL).mock(return_value=volc_response("20000000", OK_BODY))
        transcript = await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    assert transcript == Transcript(
        text="明天早上九点提醒我开会。",
        duration_ms=2499,
        utterances=(
            Utterance(0, 1705, "明天早上九点"),
            Utterance(1705, 2499, "提醒我开会。"),
        ),
        provider_log_id="logid-123",
    )
    request = route.calls.last.request
    assert request.headers["X-Api-Key"] == "volc-test-key"
    assert request.headers["X-Api-Resource-Id"] == "volc.bigasr.auc_turbo"
    assert request.headers["X-Api-Sequence"] == "-1"
    uuid.UUID(request.headers["X-Api-Request-Id"])
    assert "X-Api-App-Key" not in request.headers
    body = request_json(request)
    assert body["user"] == {"uid": "cicada"}
    assert base64.b64decode(body["audio"]["data"]) == AUDIO
    assert body["request"]["model_name"] == "bigmodel"
    assert body["request"]["enable_itn"] is True
    assert body["request"]["enable_punc"] is True
    (call,) = recorder.calls
    assert (call.kind, call.role, call.audio_ms) == ("asr", "asr", 2499)
    assert call.provider_request_id == "logid-123"
    assert call.cost_cny == Decimal("0.003124")  # 2499 / 3600000 × 4.5
    assert router.health.get("asr").status == "ok"
    await router.aclose()


async def test_request_id_is_new_for_each_request() -> None:
    router = make_router()
    with respx.mock() as mock:
        route = mock.post(VOLC_URL).mock(return_value=volc_response("20000000", OK_BODY))
        await router.asr().transcribe(AUDIO, "wav", CTX)
        await router.asr().transcribe(AUDIO, "wav", CTX)
    ids = {call.request.headers["X-Api-Request-Id"] for call in route.calls}
    assert len(ids) == 2
    await router.aclose()


async def test_old_console_auth_headers() -> None:
    raw = raw_config()
    provider = raw["providers"]["volcengine-asr"]
    del provider["api_key"]
    provider["app_key"] = "app-id"
    provider["access_key"] = "access-token"
    router = make_router(load(raw))
    with respx.mock() as mock:
        route = mock.post(VOLC_URL).mock(return_value=volc_response("20000000", OK_BODY))
        await router.asr().transcribe(AUDIO, "mp3", CTX)
    headers = route.calls.last.request.headers
    assert headers["X-Api-App-Key"] == "app-id"
    assert headers["X-Api-Access-Key"] == "access-token"
    assert "X-Api-Key" not in headers
    await router.aclose()


async def test_silence_returns_empty_text_and_still_bills() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        mock.post(VOLC_URL).mock(
            return_value=volc_response("20000003", {"audio_info": {"duration": 3000}})
        )
        transcript = await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    assert transcript.text == ""
    assert transcript.duration_ms == 3000
    assert transcript.utterances == ()
    assert recorder.calls[0].status == "ok"
    assert recorder.calls[0].audio_ms == 3000
    await router.aclose()


async def test_silence_with_empty_body() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.post(VOLC_URL).mock(
            return_value=httpx.Response(200, headers={"X-Api-Status-Code": "20000003"})
        )
        transcript = await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    assert transcript.text == ""
    await router.aclose()


@pytest.mark.parametrize(
    ("code", "error_type"),
    [
        ("45000151", AudioFormatError),
        ("45000002", AudioInputError),
        ("45000001", BadRequestError),
    ],
)
async def test_client_status_codes_are_not_retried(code: str, error_type: type[Exception]) -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        route = mock.post(VOLC_URL).mock(return_value=volc_response(code))
        with pytest.raises(error_type) as info:
            await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    assert route.call_count == 1
    assert getattr(info.value, "provider_request_id", None) == "logid-123"
    assert getattr(info.value, "retryable", None) is False
    assert recorder.calls[0].status == "error"
    assert recorder.calls[0].provider_request_id == "logid-123"
    await router.aclose()


async def test_server_busy_is_retried_then_unavailable() -> None:
    sleep = SleepRecorder()
    router = make_router(sleep=sleep)
    with respx.mock() as mock:
        route = mock.post(VOLC_URL).mock(return_value=volc_response("55000031"))
        with pytest.raises(ProviderUnavailableError) as info:
            await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    assert route.call_count == 3
    assert info.value.retryable is True
    assert router.health.get("asr").status == "unreachable"
    await router.aclose()


async def test_server_error_then_success() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.post(VOLC_URL).mock(
            side_effect=[volc_response("55000000"), volc_response("20000000", OK_BODY)]
        )
        transcript = await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    assert transcript.text == "明天早上九点提醒我开会。"
    await router.aclose()


async def test_unexpected_status_code_is_unavailable() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.post(VOLC_URL).mock(return_value=volc_response("20000001"))
        with pytest.raises(ProviderUnavailableError, match="20000001"):
            await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    await router.aclose()


@pytest.mark.parametrize(
    ("http_status", "error_type"),
    [(401, ProviderAuthError), (403, ProviderAuthError), (500, ProviderUnavailableError)],
)
async def test_http_errors(http_status: int, error_type: type[Exception]) -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.post(VOLC_URL).mock(return_value=volc_response("", http_status=http_status))
        with pytest.raises(error_type):
            await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    await router.aclose()


@pytest.mark.parametrize(
    ("audio", "fmt", "error_type"),
    [
        (b"", "ogg_opus", AudioInputError),
        (b"x" * 2000, "ogg_opus", AudioInputError),  # 测试配置的 max_bytes = 1000
        (AUDIO, "flac", AudioFormatError),
    ],
)
async def test_input_checks_happen_before_request(
    audio: bytes, fmt: str, error_type: type[Exception]
) -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(VOLC_URL)
        with pytest.raises(error_type):
            await router.asr().transcribe(audio, fmt, CTX)  # type: ignore[arg-type]
    assert route.call_count == 0
    assert recorder.calls == []
    await router.aclose()


async def test_logid_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="cicada.platform.llm.volcengine_asr")
    router = make_router()
    with respx.mock() as mock:
        mock.post(VOLC_URL).mock(return_value=volc_response("20000000", OK_BODY))
        await router.asr().transcribe(AUDIO, "ogg_opus", CTX)
    assert "logid-123" in caplog.text
    await router.aclose()
