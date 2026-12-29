"""火山引擎豆包实时语音识别 2.0（``volcengine-asr-realtime``）单元测试：

WebSocket 建连与鉴权头、session.create 参数、音频分包、VAD 分句顺序与时间戳、静音处理、
1 元/小时按时长记账、握手与事件错误映射、重试与取消、输入前置检查、日志脱敏。
"""

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

import pytest
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.frames import Close
from websockets.http11 import Response

from cicada.platform.llm.config import ModelsConfig, ProviderConfig
from cicada.platform.llm.errors import (
    AudioFormatError,
    AudioInputError,
    BadRequestError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderUnavailableError,
    RateLimitedError,
)
from cicada.platform.llm.provider_factory import DefaultProviderFactory
from cicada.platform.llm.providers import TranscriptionProvider
from cicada.platform.llm.retry import RetryPolicy
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.types import AudioInputSpec, CallContext, Transcript, Utterance
from cicada.platform.llm.usage import InMemoryUsageRecorder
from cicada.platform.llm.volcengine_asr_realtime import (
    CHUNK_BYTES,
    RealtimeSocket,
    SocketOpener,
    VolcengineRealtimeASR,
)
from tests.fakes import FakeClock
from tests.llm.support import (
    PEAK_TIME,
    VOLC_REALTIME_MODEL,
    VOLC_REALTIME_URL,
    SleepRecorder,
    load,
    volc_realtime_raw_config,
)

CTX = CallContext(purpose="records.transcribe", subject_type="record", subject_id="9")
OGG = b"OggS" + b"\x11" * 120


@dataclass
class _FakeResponse:
    headers: dict[str, str] = field(default_factory=lambda: {"X-Tt-Logid": "logid-rt-1"})


class _FakeSocket:
    """脚本化的内存 WebSocket，根据收到的客户端事件推送预设服务端帧。"""

    def __init__(
        self,
        *,
        on_create: Callable[["_FakeSocket", dict[str, Any]], None] | None = None,
        on_append: Callable[["_FakeSocket", dict[str, Any]], None] | None = None,
        on_close: Callable[["_FakeSocket", dict[str, Any]], None] | None = None,
        initial_frames: list[Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.response = _FakeResponse(
            headers={"X-Tt-Logid": "logid-rt-1"} if headers is None else headers
        )
        self.sent: list[dict[str, Any]] = []
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self._closed_exc: Exception | None = None
        self._on_create = on_create
        self._on_append = on_append
        self._on_close = on_close
        for frame in initial_frames or []:
            self._queue.put_nowait(frame)

    def push(self, frame: dict[str, Any] | str | bytes | Exception) -> None:
        if isinstance(frame, dict):
            self._queue.put_nowait(json.dumps(frame, ensure_ascii=False))
        else:
            self._queue.put_nowait(frame)

    def fail_send(self, exc: Exception) -> None:
        self._closed_exc = exc

    async def send(self, message: str) -> None:
        if self._closed_exc is not None:
            raise self._closed_exc
        payload: dict[str, Any] = json.loads(message)
        self.sent.append(payload)
        kind = payload.get("type")
        if kind == "session.create" and self._on_create is not None:
            self._on_create(self, payload)
        elif kind == "input_audio_buffer.append" and self._on_append is not None:
            self._on_append(self, payload)
        elif kind == "session.close" and self._on_close is not None:
            self._on_close(self, payload)

    async def recv(self) -> str | bytes:
        item = await self._queue.get()
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, (str, bytes))
        return item


class _ScriptedOpener:
    """按次序提供连接结果（``_FakeSocket`` 或直接抛异常），并记录每次建连参数。"""

    def __init__(self, outcomes: list[_FakeSocket | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    @asynccontextmanager
    async def __call__(
        self,
        url: str,
        *,
        headers: dict[str, str],
        open_timeout: float,
        proxy: str | Literal[True] | None,
    ) -> AsyncIterator[RealtimeSocket]:
        self.calls.append(
            {"url": url, "headers": dict(headers), "open_timeout": open_timeout, "proxy": proxy}
        )
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        yield outcome


class _RealtimeFactory(DefaultProviderFactory):
    def __init__(
        self,
        opener: SocketOpener,
        *,
        sleep: SleepRecorder | None = None,
    ) -> None:
        sleeper = sleep or SleepRecorder()
        super().__init__(
            retry=lambda p: RetryPolicy(
                max_retries=p.max_retries, sleep=sleeper, jitter=lambda: 0.0
            )
        )
        self._opener = opener

    def asr(self, name: str, config: ProviderConfig) -> TranscriptionProvider:
        if config.api == "volcengine-asr-realtime":
            return VolcengineRealtimeASR(
                name, config, opener=self._opener, retry=self._policy(config)
            )
        return super().asr(name, config)


def _router(
    opener: SocketOpener,
    *,
    config: ModelsConfig | None = None,
    recorder: InMemoryUsageRecorder | None = None,
    sleep: SleepRecorder | None = None,
    **asr_spec: Any,
) -> ModelRouter:
    cfg = config or load(volc_realtime_raw_config(**asr_spec))
    return ModelRouter(
        cfg,
        recorder or InMemoryUsageRecorder(),
        clock=FakeClock(PEAK_TIME),
        factory=_RealtimeFactory(opener, sleep=sleep),
    )


def _ok_socket(
    *,
    items: list[tuple[str, str | None, int, int, str]] | None = None,
    duration_ms: int = 7280,
    headers: dict[str, str] | None = None,
    session_id: str = "sess_1",
) -> _FakeSocket:
    """构造正常完成转写的假连接。``items`` 每项为 ``(id, prev_id, start, end, text)``。"""
    entries = (
        items
        if items is not None
        else [
            ("item_1", None, 100, 1700, "明天下午3点提醒我给妈妈打电话。"),
            ("item_2", "item_1", 2100, 7280, "然后周五晚上7点和同事吃火锅。"),
        ]
    )

    def on_create(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push({"type": "session.created", "event_id": "e1", "session": {"id": session_id}})

    def on_close(sock: _FakeSocket, _: dict[str, Any]) -> None:
        for item_id, prev_id, start_ms, end_ms, text in entries:
            sock.push(
                {
                    "type": "input_audio_buffer.speech_started",
                    "item_id": item_id,
                    "audio_start_ms": start_ms,
                }
            )
            sock.push(
                {
                    "type": "conversation.item.input_audio_transcription.partial",
                    "item_id": item_id,
                    "partial_transcript": text[:2],
                    "usage": {"type": "duration", "audio_duration_ms": min(end_ms, duration_ms)},
                }
            )
            sock.push(
                {
                    "type": "input_audio_buffer.speech_stopped",
                    "item_id": item_id,
                    "audio_end_ms": end_ms,
                }
            )
            sock.push(
                {
                    "type": "input_audio_buffer.committed",
                    "item_id": item_id,
                    "previous_item_id": prev_id,
                }
            )
            sock.push(
                {
                    "type": "conversation.item.input_audio_transcription.completed",
                    "item_id": item_id,
                    "content_index": 0,
                    "transcript": text,
                    "usage": {"type": "duration", "audio_duration_ms": duration_ms},
                }
            )
        sock.push({"type": "session.closed", "event_id": "e_end"})

    return _FakeSocket(on_create=on_create, on_close=on_close, headers=headers)


def _invalid_status(
    status: int,
    body: bytes = b"",
    *,
    log_id: str | None = "logid-http-err",
    retry_after: str | None = None,
) -> InvalidStatus:
    raw_headers: list[tuple[str, str]] = []
    if log_id is not None:
        raw_headers.append(("X-Tt-Logid", log_id))
    if retry_after is not None:
        raw_headers.append(("Retry-After", retry_after))
    # 模拟真实服务可能返回重复头（如 server-timing）
    raw_headers.append(("server-timing", "a;dur=1"))
    raw_headers.append(("server-timing", "b;dur=2"))
    return InvalidStatus(Response(status, "Err", Headers(raw_headers), body))


async def test_success_protocol_utterances_and_billing() -> None:
    socket = _ok_socket()
    opener = _ScriptedOpener([socket])
    recorder = InMemoryUsageRecorder()
    router = _router(opener, recorder=recorder, max_bytes=100_000)

    audio = b"OggS" + bytes(range(256)) * 35  # > 4096 字节，验证分包发送
    transcript = await router.asr().transcribe(audio, "ogg_opus", CTX)

    assert transcript == Transcript(
        text="明天下午3点提醒我给妈妈打电话。然后周五晚上7点和同事吃火锅。",
        duration_ms=7280,
        utterances=(
            Utterance(100, 1700, "明天下午3点提醒我给妈妈打电话。"),
            Utterance(2100, 7280, "然后周五晚上7点和同事吃火锅。"),
        ),
        provider_log_id="logid-rt-1",
    )
    assert len(opener.calls) == 1
    assert opener.calls[0]["url"] == VOLC_REALTIME_URL
    assert opener.calls[0]["headers"] == {"X-Api-Key": "volc-test-key"}

    create = socket.sent[0]
    assert create["type"] == "session.create"
    assert create["event_id"].startswith("evt_")
    input_cfg = create["session"]["audio"]["input"]
    assert input_cfg["format"] == {"type": "ogg", "rate": 16000}
    assert input_cfg["transcription"] == {"model": VOLC_REALTIME_MODEL, "delay": "high"}
    assert input_cfg["turn_detection"] == {"type": "server_vad", "silence_duration_ms": 800}
    assert create["extension"]["request"] == {"enable_itn": True, "enable_punc": True}
    assert "mode" not in create["extension"]["request"]

    appends = [ev for ev in socket.sent if ev["type"] == "input_audio_buffer.append"]
    assert len(appends) == (len(audio) + CHUNK_BYTES["ogg_opus"] - 1) // CHUNK_BYTES["ogg_opus"]
    assert b"".join(base64.b64decode(ev["audio"]) for ev in appends) == audio
    assert socket.sent[-1]["type"] == "session.close"

    (call,) = recorder.calls
    assert (call.kind, call.role, call.status, call.audio_ms) == ("asr", "asr", "ok", 7280)
    assert call.provider_request_id == "logid-rt-1"
    assert call.cost_cny == Decimal("0.002022")  # 7280 / 3,600,000 × 1
    assert router.health.get("asr").status == "ok"
    await router.aclose()


@pytest.mark.parametrize(("fmt", "expected_type"), [("mp3", "mp3"), ("wav", "wav")])
async def test_format_mapping_and_role_switches(
    fmt: Literal["mp3", "wav"], expected_type: str
) -> None:
    raw = volc_realtime_raw_config()
    raw["roles"]["asr"]["enable_itn"] = False
    raw["roles"]["asr"]["enable_punc"] = False
    socket = _ok_socket(items=[("i1", None, 0, 1000, "测试")], duration_ms=1000)
    router = _router(_ScriptedOpener([socket]), config=load(raw))

    await router.asr().transcribe(b"\x00" * 64, fmt, CTX)
    create = socket.sent[0]
    assert create["session"]["audio"]["input"]["format"]["type"] == expected_type
    assert create["extension"]["request"] == {"enable_itn": False, "enable_punc": False}
    await router.aclose()


async def test_out_of_order_items_english_spacing_word_span_and_session_id_fallback() -> None:
    def on_create(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push({"type": "session.created", "session": {"id": "sess_fallback"}})

    def on_close(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push(
            {"type": "input_audio_buffer.committed", "item_id": "item_1", "previous_item_id": None}
        )
        sock.push(
            {
                "type": "input_audio_buffer.committed",
                "item_id": "item_2",
                "previous_item_id": "item_1",
            }
        )
        # item_2 的 completed 先到，且没有 speech_started/stopped，退回用 words 时间戳
        sock.push(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "item_2",
                "transcript": "World.",
                "words": [{"start_ms": 1100, "end_ms": 1600}],
                "usage": {"audio_duration_ms": 1800},
            }
        )
        sock.push(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "item_1",
                "transcript": "Hello.",
                "words": [{"start_ms": 100, "end_ms": 900}],
                "usage": {"audio_duration_ms": 1800},
            }
        )
        sock.push({"type": "session.closed"})

    socket = _FakeSocket(on_create=on_create, on_close=on_close, headers={})
    router = _router(_ScriptedOpener([socket]))
    transcript = await router.asr().transcribe(OGG, "ogg_opus", CTX)

    assert transcript.text == "Hello. World."
    assert transcript.utterances == (
        Utterance(100, 900, "Hello."),
        Utterance(1100, 1600, "World."),
    )
    assert transcript.provider_log_id == "sess_fallback"
    await router.aclose()


async def test_silent_audio_returns_empty_text_and_bills_caller_duration() -> None:
    socket = _ok_socket(items=[], duration_ms=0)
    recorder = InMemoryUsageRecorder()
    router = _router(_ScriptedOpener([socket]), recorder=recorder)

    transcript = await router.asr().transcribe(OGG, "ogg_opus", CTX, duration_ms=3600)
    assert transcript.text == ""
    assert transcript.duration_ms == 3600
    assert transcript.utterances == ()
    assert recorder.calls[0].status == "ok"
    assert recorder.calls[0].audio_ms == 3600
    assert recorder.calls[0].cost_cny == Decimal("0.001000")  # 3600 / 3,600,000 × 1
    await router.aclose()


@pytest.mark.parametrize(
    ("status", "error_type", "expected_calls"),
    [
        (401, ProviderAuthError, 1),
        (403, ProviderAuthError, 1),
        (400, BadRequestError, 1),
        (429, RateLimitedError, 3),
        (503, ProviderUnavailableError, 3),
    ],
)
async def test_handshake_http_errors(
    status: int, error_type: type[Exception], expected_calls: int
) -> None:
    body = json.dumps(
        {
            "type": "session.failed",
            "error": {
                "type": "authentication_error",
                "code": "unauthorized",
                "message": "Invalid X-Api-Key",
            },
        }
    ).encode()
    outcomes: list[_FakeSocket | Exception] = [
        _invalid_status(status, body, retry_after="2" if status == 429 else None) for _ in range(3)
    ]
    opener = _ScriptedOpener(outcomes)
    sleep = SleepRecorder()
    recorder = InMemoryUsageRecorder()
    router = _router(opener, recorder=recorder, sleep=sleep)

    with pytest.raises(error_type) as info:
        await router.asr().transcribe(OGG, "ogg_opus", CTX)
    assert len(opener.calls) == expected_calls
    assert getattr(info.value, "provider_request_id", None) == "logid-http-err"
    if status == 429:
        assert sleep.delays == [2.0, 2.0]
    if status in (401, 403):
        assert router.health.get("asr").status == "auth_failed"
    assert recorder.calls[0].status == "error"
    await router.aclose()


@pytest.mark.parametrize(
    ("err_type", "err_code", "expected_exc", "expected_calls"),
    [
        ("authentication_error", "unauthorized", ProviderAuthError, 1),
        ("authorization_error", "forbidden", ProviderAuthError, 1),
        ("invalid_request_error", "model_not_found", ModelNotFoundError, 1),
        ("invalid_request_error", "invalid_audio", AudioFormatError, 1),
        ("invalid_request_error", "unsupported_audio_format", AudioFormatError, 1),
        ("invalid_request_error", "empty_audio", AudioInputError, 1),
        ("invalid_request_error", "session_expired", AudioInputError, 1),
        ("invalid_request_error", "invalid_value", BadRequestError, 1),
        ("rate_limit_error", "too_many_requests", RateLimitedError, 3),
        ("server_error", "server_overloaded", ProviderUnavailableError, 3),
    ],
)
async def test_session_failed_event_mapping(
    err_type: str, err_code: str, expected_exc: type[Exception], expected_calls: int
) -> None:
    def make_failing() -> _FakeSocket:
        def on_create(sock: _FakeSocket, _: dict[str, Any]) -> None:
            sock.push(
                {
                    "type": "session.failed",
                    "error": {"type": err_type, "code": err_code, "message": "boom"},
                }
            )

        return _FakeSocket(on_create=on_create)

    opener = _ScriptedOpener([make_failing() for _ in range(3)])
    router = _router(opener)
    with pytest.raises(expected_exc) as info:
        await router.asr().transcribe(OGG, "ogg_opus", CTX)
    assert len(opener.calls) == expected_calls
    assert getattr(info.value, "provider_request_id", None) == "logid-rt-1"
    await router.aclose()


async def test_server_closes_during_append_preserves_session_failed_error() -> None:
    """服务端在上传中途发 session.failed 并关连接时，不应被发送端的 ConnectionClosed 吞掉。"""

    def on_create(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push({"type": "session.created", "session": {"id": "sess_1"}})

    def on_append(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push(
            {
                "type": "session.failed",
                "error": {
                    "type": "invalid_request_error",
                    "code": "invalid_audio",
                    "message": "bad ogg",
                },
            }
        )
        sock.fail_send(ConnectionClosed(Close(1000, ""), None))

    opener = _ScriptedOpener([_FakeSocket(on_create=on_create, on_append=on_append)])
    router = _router(opener, max_bytes=100_000)
    with pytest.raises(AudioFormatError, match="invalid_audio"):
        await router.asr().transcribe(b"x" * 10_000, "ogg_opus", CTX)
    assert len(opener.calls) == 1
    await router.aclose()


async def test_transient_server_error_retries_and_succeeds() -> None:
    def on_create_fail(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push(
            {
                "type": "session.failed",
                "error": {"type": "server_error", "code": "internal_error", "message": "retry"},
            }
        )

    opener = _ScriptedOpener(
        [_FakeSocket(on_create=on_create_fail), _ok_socket(items=[("i1", None, 0, 500, "成功")])]
    )
    sleep = SleepRecorder()
    router = _router(opener, sleep=sleep)
    transcript = await router.asr().transcribe(OGG, "ogg_opus", CTX)
    assert transcript.text == "成功"
    assert len(opener.calls) == 2
    assert sleep.delays == [0.5]
    await router.aclose()


async def test_premature_session_closed_and_unexpected_disconnect_retry() -> None:
    def on_create_premature(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push({"type": "session.closed"})

    def on_create_drop(sock: _FakeSocket, _: dict[str, Any]) -> None:
        sock.push({"type": "session.created", "session": {"id": "s"}})
        sock.push(ConnectionClosed(Close(1011, "drop"), None))

    opener = _ScriptedOpener(
        [
            _FakeSocket(on_create=on_create_premature),
            _FakeSocket(on_create=on_create_drop),
            _ok_socket(items=[("i1", None, 0, 500, "恢复了")]),
        ]
    )
    router = _router(opener)
    transcript = await router.asr().transcribe(OGG, "ogg_opus", CTX)
    assert transcript.text == "恢复了"
    assert len(opener.calls) == 3
    await router.aclose()


@pytest.mark.parametrize("bad_frame", [b"\x01\x02\x03", "{not-json"])
async def test_binary_or_invalid_json_frame_is_unavailable(bad_frame: bytes | str) -> None:
    def make_bad() -> _FakeSocket:
        return _FakeSocket(on_create=lambda sock, _: sock.push(bad_frame))

    opener = _ScriptedOpener([make_bad() for _ in range(3)])
    router = _router(opener)
    with pytest.raises(ProviderUnavailableError):
        await router.asr().transcribe(OGG, "ogg_opus", CTX)
    await router.aclose()


async def test_create_and_read_timeouts_are_unavailable() -> None:
    raw = volc_realtime_raw_config()
    raw["providers"]["volcengine-asr-realtime"]["timeout_s"] = 0.02
    raw["providers"]["volcengine-asr-realtime"]["max_retries"] = 0
    # 不回 session.created → 触发等待超时
    router = _router(_ScriptedOpener([_FakeSocket()]), config=load(raw))
    with pytest.raises(ProviderUnavailableError, match="超时"):
        await router.asr().transcribe(OGG, "ogg_opus", CTX)
    await router.aclose()


@pytest.mark.parametrize(
    ("audio", "fmt", "duration_ms", "error_type"),
    [
        (b"", "ogg_opus", None, AudioInputError),
        (b"x" * 2000, "ogg_opus", None, AudioInputError),  # max_bytes = 1000
        (OGG, "ogg_opus", 7_200_001, AudioInputError),  # max_seconds = 7200
        (OGG, "flac", None, AudioFormatError),
    ],
)
async def test_input_checks_happen_before_connect(
    audio: bytes, fmt: str, duration_ms: int | None, error_type: type[Exception]
) -> None:
    opener = _ScriptedOpener([])
    recorder = InMemoryUsageRecorder()
    router = _router(opener, recorder=recorder)
    with pytest.raises(error_type):
        await router.asr().transcribe(audio, fmt, CTX, duration_ms=duration_ms)  # type: ignore[arg-type]
    assert opener.calls == []
    assert recorder.calls == []
    await router.aclose()


def test_input_spec_comes_from_config() -> None:
    router = _router(_ScriptedOpener([]))
    assert router.asr().input_spec == AudioInputSpec(
        formats=("ogg_opus", "mp3", "wav"), max_seconds=7200, max_bytes=1000, segment_seconds=300
    )


async def test_logid_logged_without_transcript_or_key(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="cicada.platform.llm.volcengine_asr_realtime")
    router = _router(_ScriptedOpener([_ok_socket()]))
    await router.asr().transcribe(OGG, "ogg_opus", CTX)
    assert "logid-rt-1" in caplog.text
    assert "妈妈" not in caplog.text
    assert "volc-test-key" not in caplog.text
    await router.aclose()
