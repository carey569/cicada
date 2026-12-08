"""``openai-chat-audio`` 适配器：用 Chat Completions 的 ``input_audio`` 做语音转写。

用于能「听」音频的对话模型，例如火山方舟（Ark）上的 ``doubao-seed-2-0-mini``：

- 一次非流式请求：一条用户消息 = 音频（base64 内联，``format`` 为 ``mp3`` / ``wav``）+ 转写指令。
- provider 的 ``extra_body`` 原样合并进请求体（Ark 用 ``{"thinking": {"type": "disabled"}}`` 关闭思考）。
- 按 token 计费：``Transcript.usage`` 带上 ``prompt_tokens``（含音频 token）和 ``completion_tokens``。
- 服务商不返回音频时长和分句时间戳：``duration_ms`` 为 0（路由层用调用方给的时长补上），
  ``utterances`` 为空。
- 没有人声时提示词要求输出 ``[无语音]``；这个标记和明显不是转写的说明文字
  （「音频中没有检测到语音」）都转成空字符串，和火山引擎的静音结果一致。

错误映射、超时、重试与 ``openai-completions`` 相同；400 且错误说明提到音频格式时转成
``AudioFormatError``（不重试）。日志只写请求 ID、用量和耗时，不写转写内容。
"""

import base64
import logging
import re
import time
from typing import Any

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletion

from cicada.platform.llm.config import AsrRoleConfig, ProviderConfig
from cicada.platform.llm.errors import (
    AudioFormatError,
    BadRequestError,
    ContentRefusedError,
    ContextTooLongError,
    LLMError,
    OutputTruncatedError,
    ProviderUnavailableError,
)
from cicada.platform.llm.openai_completions.client import http_timeout
from cicada.platform.llm.openai_completions.errors import (
    CAUGHT_ERRORS,
    map_openai_error,
    request_id_from,
)
from cicada.platform.llm.openai_completions.stream import (
    normalize_finish_reason,
    usage_from_openai,
)
from cicada.platform.llm.retry import RetryPolicy, call_with_retry
from cicada.platform.llm.types import AudioFormat, Transcript

logger = logging.getLogger(__name__)

NO_SPEECH_MARKER = "[无语音]"
"""提示词约定：没有人声时模型只输出这个标记。"""
INPUT_AUDIO_FORMATS: dict[AudioFormat, str] = {"mp3": "mp3", "wav": "wav"}
"""中性格式 → ``input_audio.format``；Ark 实测不支持 ogg。"""
MAX_NOTE_CHARS = 40
"""不超过这么长、又像「没有语音」之类说明的输出，按无语音处理（真正的转写不会被误判得太多）。"""

_LABEL_RE = re.compile(
    r"^\s*(?:转写结果|转写文本|转写内容|转写|识别结果|transcription|transcript)\s*[:：]\s*",
    re.IGNORECASE,
)
_QUOTES = "\"'“”‘’「」『』"
_BRACKETED_RE = re.compile(r"^[（(\[【〔<《].{0,20}[）)\]】〕>》][。.]?$")
_SUBJECT_RE = re.compile(r"音频|录音|语音|人声|转写|audio|speech|voice|transcri", re.IGNORECASE)
_NEGATION_RE = re.compile(
    r"没有|未(?:检测|识别|听)|无(?:语音|人声|声音|内容|法)|不包含|不含|静音|空白|噪音|噪声"
    r"|听不(?:清|到)|抱歉|对不起|sorry|\bno\b|\bnot\b|silen",
    re.IGNORECASE,
)


def transcription_prompt(role: AsrRoleConfig) -> str:
    """转写指令（跟在音频后面的那段文字）。"""
    parts = ["把这段音频逐字转写成文字，只输出转写结果，不要解释、总结或翻译，也不要加标题或引号。"]
    if role.enable_punc:
        parts.append("按语义加上标点。")
    if role.enable_itn:
        parts.append("数字、日期、时间、金额用阿拉伯数字书写。")
    parts.append(
        f"如果音频里没有可辨认的人声（静音、只有噪声或音乐），只输出 {NO_SPEECH_MARKER}，不要输出其它内容。"
    )
    return "".join(parts)


def _looks_like_note(text: str) -> bool:
    """短文本是不是「没有语音 / 无法识别」之类的说明，而不是转写。"""
    if len(text) > MAX_NOTE_CHARS:
        return False
    if _BRACKETED_RE.match(text):
        return True
    return bool(_SUBJECT_RE.search(text) and _NEGATION_RE.search(text))


def clean_transcript(raw: str | None) -> str:
    """模型输出 → 转写文本：去掉「转写结果：」这类前缀和整段的引号；无语音标记、说明文字返回空字符串。"""
    text = _LABEL_RE.sub("", (raw or "").strip(), count=1).strip()
    if len(text) >= 2 and text[0] in _QUOTES and text[-1] in _QUOTES:
        text = text[1:-1].strip()
    normalized = text.replace("［", "[").replace("］", "]")
    if NO_SPEECH_MARKER in normalized:
        rest = normalized.replace(NO_SPEECH_MARKER, "").strip()
        if len(rest) <= MAX_NOTE_CHARS:
            return ""
        text = rest
    if text and _looks_like_note(text):
        logger.warning("转写输出像是说明文字（%s 字），按无语音处理", len(text))
        return ""
    return text


def _is_format_error(err: LLMError) -> bool:
    if not isinstance(err, BadRequestError) or isinstance(err, ContextTooLongError):
        return False
    message = err.message.lower()
    return "format" in message and ("audio" in message or "音频" in message)


class OpenAIChatAudioASR:
    """一个 ``openai-chat-audio`` provider。"""

    def __init__(
        self,
        name: str,
        config: ProviderConfig,
        client: AsyncOpenAI,
        *,
        retry: RetryPolicy | None = None,
    ) -> None:
        self.name = name
        self._config = config
        self._client = client
        self._retry = retry or RetryPolicy(max_retries=config.max_retries)

    def _map_error(self, err: BaseException, model: str) -> LLMError:
        mapped = map_openai_error(err, provider=self.name, model=model)
        if _is_format_error(mapped):
            return AudioFormatError(
                mapped.message,
                provider=self.name,
                model=model,
                status=mapped.status,
                provider_request_id=mapped.provider_request_id,
            )
        return mapped

    def _params(self, audio: bytes, fmt: AudioFormat, role: AsrRoleConfig) -> dict[str, Any]:
        audio_format = INPUT_AUDIO_FORMATS.get(fmt)
        if audio_format is None:
            raise AudioFormatError(
                f"{self.name} 只支持 {', '.join(INPUT_AUDIO_FORMATS)}，收到 {fmt}",
                provider=self.name,
                model=role.model,
            )
        params: dict[str, Any] = {
            "model": role.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": base64.b64encode(audio).decode("ascii"),
                                "format": audio_format,
                            },
                        },
                        {"type": "text", "text": transcription_prompt(role)},
                    ],
                }
            ],
            "timeout": http_timeout(self._config),
        }
        if self._config.extra_body:
            params["extra_body"] = dict(self._config.extra_body)
        return params

    async def transcribe(self, audio: bytes, fmt: AudioFormat, role: AsrRoleConfig) -> Transcript:
        """转写一段音频（格式、大小、时长由路由层先检查过）。

        Raises:
            AudioFormatError: 格式不是 mp3 / wav，或服务端说格式不支持。
            OutputTruncatedError: 输出被截断（音频太长，应当切段）。
            ContentRefusedError: 模型拒绝输出。
            LLMError: 其它失败（鉴权、限流、5xx 等）。
        """
        params = self._params(audio, fmt, role)
        started = time.monotonic()

        async def attempt() -> tuple[ChatCompletion, str | None]:
            try:
                raw = await self._client.chat.completions.with_raw_response.create(**params)
                completion: ChatCompletion = raw.parse()
            except CAUGHT_ERRORS as err:
                raise self._map_error(err, role.model) from err
            request_id = request_id_from(raw.headers) or completion.id or None
            if not completion.choices:
                raise ProviderUnavailableError(
                    "响应里没有 choices",
                    provider=self.name,
                    model=role.model,
                    provider_request_id=request_id,
                )
            return completion, request_id

        completion, request_id = await call_with_retry(
            attempt, self._retry, what=f"{self.name}/{role.model} asr"
        )
        choice = completion.choices[0]
        usage = usage_from_openai(completion.usage)
        logger.info(
            "语音转写响应 provider=%s request_id=%s 输入 %s token 输出 %s token 耗时=%sms",
            self.name,
            request_id,
            usage.input_tokens,
            usage.output_tokens,
            int((time.monotonic() - started) * 1000),
        )
        finish_reason = normalize_finish_reason(choice.finish_reason)
        common: dict[str, Any] = {
            "provider": self.name,
            "model": role.model,
            "provider_request_id": request_id,
        }
        if finish_reason == "length":
            raise OutputTruncatedError("转写输出被截断（音频太长，应当切段）", **common)
        if finish_reason == "content_filter":
            raise ContentRefusedError("模型拒绝输出转写结果（content_filter）", **common)
        return Transcript(
            text=clean_transcript(choice.message.content),
            duration_ms=0,
            provider_log_id=request_id,
            usage=usage,
        )

    async def aclose(self) -> None:
        """关闭 HTTP 连接。"""
        await self._client.close()
