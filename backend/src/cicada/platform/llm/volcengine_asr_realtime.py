"""火山引擎豆包语音「实时语音识别（WebSocket Realtime JSON 协议）」适配器。

对应豆包流式语音识别模型 2.0（``seed-asr-realtime-2.0``）等 Realtime 模型：

- WebSocket 路径：``wss://openspeech.bytedance.com/api/v3/speech-to-text/realtime``
- 鉴权头：``X-Api-Key``（控制台 > API Key 管理）
- 流程：建连（记录握手响应头 ``X-Tt-Logid``）→ 发送 ``session.create``（标准转写 +
  ``server_vad`` 自动分句 + ``delay="high"``）→ 收到 ``session.created`` → 分块发送
  ``input_audio_buffer.append``（base64）→ 发送 ``session.close`` → 持续接收直到
  ``session.closed``。
- 结果：按 ``previous_item_id`` 链拼接全部 ``conversation.item.input_audio_transcription.completed``
  事件为全文和带时间戳的 ``Utterance``；音频时长取 ``usage.audio_duration_ms``（静音时服务端
  无转写事件，返回空文本，时长由路由层用调用方提供的值补齐并照常按时长计费）。
- 日志只写 ``X-Tt-Logid``、时长、句数和耗时，不写密钥和转写文本。
"""

import asyncio
import base64
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from cicada.platform.llm.config import AsrRoleConfig, ProviderConfig
from cicada.platform.llm.errors import (
    AudioFormatError,
    AudioInputError,
    BadRequestError,
    LLMError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderUnavailableError,
    RateLimitedError,
)
from cicada.platform.llm.openai_completions.errors import parse_retry_after
from cicada.platform.llm.retry import RetryPolicy, call_with_retry
from cicada.platform.llm.types import AudioFormat, Transcript, Utterance

logger = logging.getLogger(__name__)

SAMPLE_RATE_HZ = 16000
"""records 统一转码成 16 kHz 单声道。"""
VAD_SILENCE_MS = 800
"""服务端 VAD 断句静音阈值（官方文档默认值）。"""
CREATE_TIMEOUT_CAP_S = 30.0
CLOSE_TIMEOUT_S = 5.0
PING_INTERVAL_S = 20.0
PING_TIMEOUT_S = 20.0
MAX_MESSAGE_BYTES = 16 * 1024 * 1024

AUDIO_FORMAT_MAP: dict[AudioFormat, str] = {
    "ogg_opus": "ogg",
    "mp3": "mp3",
    "wav": "wav",
}
"""中性音频格式 → Realtime 协议的 ``format.type``。"""

CHUNK_BYTES: dict[AudioFormat, int] = {
    "ogg_opus": 4096,
    "mp3": 4096,
    "wav": 16384,
}
"""分包大小：``ogg_opus`` / ``mp3`` 约 1 秒一包，``wav`` 约 0.5 秒一包（偶数，不切半个 16-bit 采样）。"""

_AUDIO_FORMAT_CODES = frozenset({"unsupported_audio_format", "invalid_audio"})
_AUDIO_INPUT_CODES = frozenset({"empty_audio", "session_expired"})
_RETRYABLE_ERROR_CODES = frozenset(
    {
        "session_conflict",
        "audio_input_timeout",
        "session_closed",
        "server_overloaded",
        "internal_error",
        "audio_decoder_error",
        "audio_processing_error",
    }
)


class RealtimeSocket(Protocol):
    """WebSocket 连接最小接口（便于测试替换）。"""

    response: Any

    async def send(self, message: str) -> None:
        """发送一条文本帧。"""
        ...

    async def recv(self) -> str | bytes:
        """接收一条帧。"""
        ...


class SocketOpener(Protocol):
    """打开一条 WebSocket 连接。"""

    def __call__(
        self,
        url: str,
        *,
        headers: dict[str, str],
        open_timeout: float,
        proxy: str | Literal[True] | None,
    ) -> AbstractAsyncContextManager[RealtimeSocket]:
        """返回异步上下文管理器，进入时建连、退出时关闭。"""
        ...


@asynccontextmanager
async def _default_open(
    url: str,
    *,
    headers: dict[str, str],
    open_timeout: float,
    proxy: str | Literal[True] | None,
) -> AsyncIterator[RealtimeSocket]:
    async with ws_connect(
        url,
        additional_headers=headers,
        open_timeout=open_timeout,
        close_timeout=CLOSE_TIMEOUT_S,
        ping_interval=PING_INTERVAL_S,
        ping_timeout=PING_TIMEOUT_S,
        max_size=MAX_MESSAGE_BYTES,
        proxy=proxy,
    ) as ws:
        yield ws


class _RealtimeWord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start_ms: float | None = None
    end_ms: float | None = None


class _RealtimeUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    audio_duration_ms: int | None = None


class _RealtimeSession(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | None = None


class _RealtimeItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | None = None


class _RealtimeErrorDetail(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str = ""
    code: str = ""
    message: str = ""


class _RealtimeEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    item_id: str | None = None
    previous_item_id: str | None = None
    audio_start_ms: int | None = None
    audio_end_ms: int | None = None
    transcript: str | None = None
    words: list[_RealtimeWord] | None = None
    usage: _RealtimeUsage | None = None
    session: _RealtimeSession | None = None
    item: _RealtimeItem | None = None
    error: _RealtimeErrorDetail | None = None


@dataclass
class _SessionState:
    """一次转写会话收集到的事件状态。"""

    log_id: str | None = None
    session_id: str | None = None
    starts: dict[str, int] = field(default_factory=dict)
    ends: dict[str, int] = field(default_factory=dict)
    prev_of: dict[str, str | None] = field(default_factory=dict)
    completed_order: list[str] = field(default_factory=list)
    completed_text: dict[str, str] = field(default_factory=dict)
    completed_spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    max_duration_ms: int = 0

    @property
    def trace_id(self) -> str | None:
        return self.log_id or self.session_id


def _event_id() -> str:
    return f"evt_{uuid.uuid4().hex}"


def _header(headers: Any, name: str) -> str | None:
    """从响应头里安全取值（兼容 websockets 的多值 Headers 和普通 dict）。"""
    if headers is None:
        return None
    get_all = getattr(headers, "get_all", None)
    if callable(get_all):
        values = get_all(name)
        return str(values[0]) if values else None
    value = headers.get(name)
    return str(value) if value is not None else None


def _ordered_item_ids(completed_ids: list[str], prev_of: dict[str, str | None]) -> list[str]:
    """按 ``previous_item_id`` 链表排列已完成的 item；缺少链接时保持到达顺序。"""
    if not prev_of:
        return completed_ids
    children: dict[str | None, list[str]] = {}
    for item_id, prev_id in prev_of.items():
        children.setdefault(prev_id, []).append(item_id)
    known = set(prev_of)
    roots = [
        item_id for item_id, prev_id in prev_of.items() if prev_id is None or prev_id not in known
    ]
    ordered_all: list[str] = []
    seen: set[str] = set()
    stack = list(reversed(roots))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        ordered_all.append(current)
        for nxt in reversed(children.get(current, [])):
            if nxt not in seen:
                stack.append(nxt)
    completed_set = set(completed_ids)
    result = [item_id for item_id in ordered_all if item_id in completed_set]
    result_set = set(result)
    result.extend(item_id for item_id in completed_ids if item_id not in result_set)
    return result


def _join_utterances(texts: Sequence[str]) -> str:
    """拼合同一段音频里的多句转写：相邻两句边界都是 ASCII 字符时补空格，中文直接相连。"""
    parts: list[str] = []
    for raw in texts:
        text = raw.strip()
        if not text:
            continue
        if parts and parts[-1][-1].isascii() and text[0].isascii():
            parts.append(" ")
        parts.append(text)
    return "".join(parts)


class VolcengineRealtimeASR:
    """一个 ``volcengine-asr-realtime`` provider。"""

    def __init__(
        self,
        name: str,
        config: ProviderConfig,
        *,
        opener: SocketOpener | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        if config.base_url is None or config.api_key is None:
            raise ValueError("volcengine-asr-realtime 的 provider 必须配置 base_url 和 api_key")
        self.name = name
        self._config = config
        self._url = str(config.base_url)
        self._api_key = config.api_key.get_secret_value()
        self._open = opener or _default_open
        self._retry = retry or RetryPolicy(max_retries=config.max_retries)

    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self._api_key}

    @staticmethod
    def _session_create_event(fmt: AudioFormat, role: AsrRoleConfig) -> dict[str, Any]:
        # 注意：seed-asr-realtime-2.0 不允许传入 extension.request.mode，否则建会话失败。
        return {
            "type": "session.create",
            "event_id": _event_id(),
            "session": {
                "type": "transcription",
                "audio": {
                    "input": {
                        "format": {"type": AUDIO_FORMAT_MAP[fmt], "rate": SAMPLE_RATE_HZ},
                        "transcription": {
                            "model": role.model,
                            "delay": "high",
                        },
                        "turn_detection": {
                            "type": "server_vad",
                            "silence_duration_ms": VAD_SILENCE_MS,
                        },
                    }
                },
            },
            "extension": {
                "request": {
                    "enable_itn": role.enable_itn,
                    "enable_punc": role.enable_punc,
                }
            },
        }

    def _handshake_error(self, err: InvalidStatus, model: str) -> LLMError:
        response = err.response
        status = response.status_code
        log_id = _header(response.headers, "X-Tt-Logid")
        body_text = (response.body or b"").decode("utf-8", errors="replace").strip()
        detail = body_text[:300]
        if body_text:
            try:
                parsed = _RealtimeEvent.model_validate_json(body_text)
                if parsed.error is not None and parsed.error.message:
                    detail = f"{parsed.error.code or parsed.error.type}: {parsed.error.message}"
            except ValidationError:
                pass
        message = f"HTTP {status}: {detail}".strip(": ")
        common: dict[str, Any] = {
            "provider": self.name,
            "model": model,
            "status": status,
            "provider_request_id": log_id,
        }
        if status in (401, 402, 403):
            return ProviderAuthError(message, **common)
        if status == 429:
            return RateLimitedError(
                message,
                **common,
                retry_after=parse_retry_after(_header(response.headers, "retry-after")),
            )
        if status >= 500:
            return ProviderUnavailableError(message, **common)
        return BadRequestError(message, **common)

    def _event_error(
        self, error: _RealtimeErrorDetail | None, model: str, trace_id: str | None
    ) -> LLMError:
        err_type = error.type if error else ""
        code = error.code if error else ""
        detail = error.message if error else ""
        text = " ".join(part for part in (code or err_type, detail) if part) or "服务端返回未知错误"
        common: dict[str, Any] = {
            "provider": self.name,
            "model": model,
            "provider_request_id": trace_id,
        }
        if err_type in ("authentication_error", "authorization_error"):
            return ProviderAuthError(text, **common)
        if err_type == "rate_limit_error":
            return RateLimitedError(text, **common)
        if code == "model_not_found":
            return ModelNotFoundError(text, **common)
        if code in _AUDIO_FORMAT_CODES:
            return AudioFormatError(text, **common)
        if code in _AUDIO_INPUT_CODES:
            return AudioInputError(text, **common)
        if err_type == "server_error" or code in _RETRYABLE_ERROR_CODES:
            return ProviderUnavailableError(text, **common)
        if err_type == "invalid_request_error":
            return BadRequestError(text, **common)
        return ProviderUnavailableError(text, **common)

    def _parse_event(self, raw: str, model: str, trace_id: str | None) -> _RealtimeEvent:
        try:
            return _RealtimeEvent.model_validate_json(raw)
        except ValidationError as err:
            raise ProviderUnavailableError(
                f"服务端事件格式不对：{err.error_count()} 处错误",
                provider=self.name,
                model=model,
                provider_request_id=trace_id,
            ) from err

    def _handle_event(
        self,
        event: _RealtimeEvent,
        state: _SessionState,
        created: asyncio.Event,
        closing: asyncio.Event,
        model: str,
    ) -> bool:
        """处理一条下行事件；返回 True 表示会话正常结束（收到 ``session.closed``）。"""
        if event.usage and event.usage.audio_duration_ms:
            state.max_duration_ms = max(state.max_duration_ms, event.usage.audio_duration_ms)

        kind = event.type
        if kind == "session.created":
            if event.session and event.session.id:
                state.session_id = event.session.id
            created.set()
            return False
        if kind == "input_audio_buffer.speech_started" and event.item_id is not None:
            if event.audio_start_ms is not None:
                state.starts[event.item_id] = event.audio_start_ms
            return False
        if kind == "input_audio_buffer.speech_stopped" and event.item_id is not None:
            if event.audio_end_ms is not None:
                state.ends[event.item_id] = event.audio_end_ms
            return False
        if kind == "input_audio_buffer.committed" and event.item_id is not None:
            state.prev_of[event.item_id] = event.previous_item_id
            return False
        if (
            kind == "conversation.item.added"
            and event.item is not None
            and event.item.id is not None
            and event.item.id not in state.prev_of
        ):
            state.prev_of[event.item.id] = event.previous_item_id
            return False
        if kind == "conversation.item.input_audio_transcription.completed":
            item_id = event.item_id or f"anon_{len(state.completed_order)}"
            if item_id not in state.completed_text:
                state.completed_order.append(item_id)
            state.completed_text[item_id] = event.transcript or ""
            if event.words:
                starts = [int(w.start_ms) for w in event.words if w.start_ms is not None]
                ends = [int(w.end_ms) for w in event.words if w.end_ms is not None]
                if starts and ends:
                    state.completed_spans[item_id] = (min(starts), max(ends))
            return False
        if kind in ("session.failed", "error"):
            raise self._event_error(event.error, model, state.trace_id)
        if kind == "session.closed":
            if not closing.is_set():
                raise ProviderUnavailableError(
                    "服务端在 session.close 前提前结束会话",
                    provider=self.name,
                    model=model,
                    provider_request_id=state.trace_id,
                )
            return True
        return False

    @staticmethod
    def _build_transcript(state: _SessionState) -> Transcript:
        ordered = _ordered_item_ids(state.completed_order, state.prev_of)
        utterances: list[Utterance] = []
        cursor_ms = 0
        for item_id in ordered:
            text = state.completed_text.get(item_id, "").strip()
            if not text:
                continue
            word_span = state.completed_spans.get(item_id)
            start_ms = state.starts.get(item_id)
            if start_ms is None:
                start_ms = word_span[0] if word_span is not None else cursor_ms
            end_ms = state.ends.get(item_id)
            if end_ms is None:
                end_ms = (
                    word_span[1] if word_span is not None else max(start_ms, state.max_duration_ms)
                )
            end_ms = max(start_ms, end_ms)
            utterances.append(Utterance(start_ms=start_ms, end_ms=end_ms, text=text))
            cursor_ms = end_ms
        return Transcript(
            text=_join_utterances([u.text for u in utterances]),
            duration_ms=state.max_duration_ms,
            utterances=tuple(utterances),
            provider_log_id=state.trace_id,
        )

    async def _send_json(
        self,
        ws: RealtimeSocket,
        payload: dict[str, Any],
        timeout: float,
        model: str,
        trace_id: str | None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False)
        try:
            await asyncio.wait_for(ws.send(raw), timeout=timeout)
        except TimeoutError as err:
            raise ProviderUnavailableError(
                "发送事件超时",
                provider=self.name,
                model=model,
                provider_request_id=trace_id,
            ) from err

    async def _run_session(self, audio: bytes, fmt: AudioFormat, role: AsrRoleConfig) -> Transcript:
        started = time.monotonic()
        read_timeout = self._config.timeout_s
        io_timeout = min(read_timeout, CREATE_TIMEOUT_CAP_S)
        proxy: str | Literal[True] | None = (
            self._config.proxy if self._config.proxy is not None else True
        )
        try:
            async with self._open(
                self._url,
                headers=self._headers(),
                open_timeout=self._config.connect_timeout_s,
                proxy=proxy,
            ) as ws:
                response = getattr(ws, "response", None)
                state = _SessionState(
                    log_id=_header(getattr(response, "headers", None), "X-Tt-Logid")
                )
                created = asyncio.Event()
                closing = asyncio.Event()

                async def send_loop() -> None:
                    try:
                        await self._send_json(
                            ws,
                            self._session_create_event(fmt, role),
                            io_timeout,
                            role.model,
                            state.trace_id,
                        )
                        try:
                            await asyncio.wait_for(created.wait(), timeout=io_timeout)
                        except TimeoutError as err:
                            raise ProviderUnavailableError(
                                "等待 session.created 超时",
                                provider=self.name,
                                model=role.model,
                                provider_request_id=state.trace_id,
                            ) from err
                        chunk_size = CHUNK_BYTES[fmt]
                        for offset in range(0, len(audio), chunk_size):
                            chunk = audio[offset : offset + chunk_size]
                            await self._send_json(
                                ws,
                                {
                                    "type": "input_audio_buffer.append",
                                    "event_id": _event_id(),
                                    "audio": base64.b64encode(chunk).decode("ascii"),
                                },
                                io_timeout,
                                role.model,
                                state.trace_id,
                            )
                        closing.set()
                        await self._send_json(
                            ws,
                            {"type": "session.close", "event_id": _event_id()},
                            io_timeout,
                            role.model,
                            state.trace_id,
                        )
                    except ConnectionClosed:
                        # 服务端可能已发 session.failed 并关闭连接；交由 recv_loop 读出真实错误。
                        return

                async def recv_loop() -> None:
                    while True:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=read_timeout)
                        except TimeoutError as err:
                            raise ProviderUnavailableError(
                                "等待服务端事件超时",
                                provider=self.name,
                                model=role.model,
                                provider_request_id=state.trace_id,
                            ) from err
                        except ConnectionClosed as err:
                            raise ProviderUnavailableError(
                                f"未收到 session.closed，WebSocket 已关闭（{err}）",
                                provider=self.name,
                                model=role.model,
                                provider_request_id=state.trace_id,
                            ) from err
                        if not isinstance(raw, str):
                            raise ProviderUnavailableError(
                                "收到非 JSON 二进制帧",
                                provider=self.name,
                                model=role.model,
                                provider_request_id=state.trace_id,
                            )
                        event = self._parse_event(raw, role.model, state.trace_id)
                        if self._handle_event(event, state, created, closing, role.model):
                            return

                sender = asyncio.create_task(send_loop())
                receiver = asyncio.create_task(recv_loop())
                try:
                    done, _ = await asyncio.wait(
                        (sender, receiver), return_when=asyncio.FIRST_COMPLETED
                    )
                    if receiver in done:
                        receiver.result()
                        await sender
                    else:
                        sender.result()
                        await receiver
                finally:
                    for task in (sender, receiver):
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(sender, receiver, return_exceptions=True)

                transcript = self._build_transcript(state)
                logger.info(
                    "火山引擎实时语音识别完成 model=%s logid=%s 时长=%sms 分句=%s 耗时=%sms",
                    role.model,
                    transcript.provider_log_id,
                    transcript.duration_ms,
                    len(transcript.utterances),
                    int((time.monotonic() - started) * 1000),
                )
                return transcript
        except LLMError:
            raise
        except InvalidStatus as err:
            raise self._handshake_error(err, role.model) from err
        except TimeoutError as err:
            raise ProviderUnavailableError(
                f"连接超时（{type(err).__name__}）", provider=self.name, model=role.model
            ) from err
        except (OSError, WebSocketException) as err:
            raise ProviderUnavailableError(
                f"连接失败（{type(err).__name__}）", provider=self.name, model=role.model
            ) from err

    async def transcribe(self, audio: bytes, fmt: AudioFormat, role: AsrRoleConfig) -> Transcript:
        """转写一段音频（格式、大小、时长由路由层先检查过）。"""
        if fmt not in AUDIO_FORMAT_MAP:
            raise AudioFormatError(
                f"{self.name} 只支持 {', '.join(AUDIO_FORMAT_MAP)}，收到 {fmt}",
                provider=self.name,
                model=role.model,
            )

        async def attempt() -> Transcript:
            return await self._run_session(audio, fmt, role)

        return await call_with_retry(attempt, self._retry, what=f"{self.name}/{role.model} asr")

    async def aclose(self) -> None:
        """每次转写独立建连并在结束后关闭，这里无需额外清理。"""
        return
