"""火山引擎豆包语音「大模型录音文件识别（极速版）」适配器（模型层详细设计 §8）。

同步接口，一次请求返回结果：``POST .../api/v3/auc/bigmodel/recognize/flash``，音频 base64 内联。
先看 HTTP 状态码，再看响应头 ``X-Api-Status-Code``；每次响应的 ``X-Tt-Logid`` 都写日志并作为
``provider_request_id`` 返回（找火山引擎排查问题时要用）。
"""

import base64
import logging
import time
import uuid
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from cicada.platform.llm.config import AsrRoleConfig, ProviderConfig
from cicada.platform.llm.errors import (
    AudioFormatError,
    AudioInputError,
    BadRequestError,
    LLMError,
    ProviderAuthError,
    ProviderUnavailableError,
    RateLimitedError,
)
from cicada.platform.llm.openai_completions.client import http_timeout
from cicada.platform.llm.openai_completions.errors import parse_retry_after
from cicada.platform.llm.retry import RetryPolicy, call_with_retry
from cicada.platform.llm.types import AudioFormat, Transcript, Utterance

logger = logging.getLogger(__name__)

STATUS_OK = "20000000"
STATUS_SILENT = "20000003"
STATUS_INVALID_PARAMS = "45000001"
STATUS_EMPTY_AUDIO = "45000002"
STATUS_BAD_FORMAT = "45000151"
SERVER_ERROR_PREFIX = "550"
LARGE_AUDIO_BYTES = 20 * 1024 * 1024
"""官方建议 20 MB 以内，超过只告警。"""
USER_UID = "cicada"
"""固定值，不放任何个人信息。"""


class _VolcUtterance(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start_time: int
    end_time: int
    text: str


class _VolcResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = ""
    utterances: list[_VolcUtterance] = []


class _VolcAudioInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    duration: float = 0


class _VolcResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    result: _VolcResult | None = None
    audio_info: _VolcAudioInfo | None = None


class VolcengineFlashASR:
    """一个 ``volcengine-asr`` provider。"""

    def __init__(
        self,
        name: str,
        config: ProviderConfig,
        *,
        http: httpx.AsyncClient | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        if config.base_url is None or not config.resource_id:
            raise ValueError("volcengine-asr 的 provider 必须配置 base_url 和 resource_id")
        self.name = name
        self._config = config
        self._url = str(config.base_url)
        self._http = http or httpx.AsyncClient(proxy=config.proxy, timeout=http_timeout(config))
        self._retry = retry or RetryPolicy(max_retries=config.max_retries)

    def _headers(self) -> dict[str, str]:
        config = self._config
        headers = {
            "X-Api-Resource-Id": config.resource_id or "",
            "X-Api-Request-Id": str(uuid.uuid4()),
            "X-Api-Sequence": "-1",
            "Content-Type": "application/json",
        }
        if config.api_key is not None:
            headers["X-Api-Key"] = config.api_key.get_secret_value()
        elif config.app_key is not None and config.access_key is not None:
            headers["X-Api-App-Key"] = config.app_key.get_secret_value()
            headers["X-Api-Access-Key"] = config.access_key.get_secret_value()
        return headers

    @staticmethod
    def _body(audio: bytes, role: AsrRoleConfig) -> dict[str, Any]:
        return {
            "user": {"uid": USER_UID},
            "audio": {"data": base64.b64encode(audio).decode("ascii")},
            "request": {
                "model_name": role.model,
                "enable_itn": role.enable_itn,
                "enable_punc": role.enable_punc,
                "show_utterances": True,
            },
        }

    def _http_error(self, response: httpx.Response, model: str, log_id: str | None) -> LLMError:
        status = response.status_code
        message = f"HTTP {status}: {response.text[:300]}"
        common: dict[str, Any] = {
            "provider": self.name,
            "model": model,
            "status": status,
            "provider_request_id": log_id,
        }
        if status in (401, 403):
            return ProviderAuthError(message, **common)
        if status == 429:
            return RateLimitedError(
                message,
                **common,
                retry_after=parse_retry_after(response.headers.get("retry-after")),
            )
        if status >= 500:
            return ProviderUnavailableError(message, **common)
        return BadRequestError(message, **common)

    def _status_error(self, code: str, message: str, model: str, log_id: str | None) -> LLMError:
        text = f"X-Api-Status-Code={code} {message}".strip()
        common: dict[str, Any] = {
            "provider": self.name,
            "model": model,
            "provider_request_id": log_id,
        }
        if code == STATUS_INVALID_PARAMS:
            return BadRequestError(text, **common)
        if code == STATUS_EMPTY_AUDIO:
            return AudioInputError(text, **common)
        if code == STATUS_BAD_FORMAT:
            return AudioFormatError(text, **common)
        if not code.startswith(SERVER_ERROR_PREFIX):
            logger.warning("火山引擎返回了极速版不应出现的状态码 %s（logid=%s）", code, log_id)
        return ProviderUnavailableError(text, **common)

    def _parse(
        self, response: httpx.Response, model: str, log_id: str | None, silent: bool
    ) -> Transcript:
        try:
            data = (
                _VolcResponse.model_validate_json(response.content)
                if response.content
                else _VolcResponse()
            )
        except ValidationError as err:
            if silent:
                data = _VolcResponse()
            else:
                raise ProviderUnavailableError(
                    f"响应格式不对：{err.error_count()} 处错误",
                    provider=self.name,
                    model=model,
                    provider_request_id=log_id,
                ) from err
        duration_ms = int(data.audio_info.duration) if data.audio_info else 0
        if silent:
            return Transcript(text="", duration_ms=duration_ms, provider_log_id=log_id)
        if data.result is None:
            raise ProviderUnavailableError(
                "响应里没有 result", provider=self.name, model=model, provider_request_id=log_id
            )
        utterances = tuple(
            Utterance(start_ms=u.start_time, end_ms=u.end_time, text=u.text)
            for u in data.result.utterances
        )
        return Transcript(
            text=data.result.text,
            duration_ms=duration_ms,
            utterances=utterances,
            provider_log_id=log_id,
        )

    async def transcribe(self, audio: bytes, fmt: AudioFormat, role: AsrRoleConfig) -> Transcript:
        """转写一段音频（格式、大小由路由层先检查过）。"""
        if len(audio) > LARGE_AUDIO_BYTES:
            logger.warning("音频 %s 字节，超过官方建议的 20 MB", len(audio))
        body = self._body(audio, role)

        async def attempt() -> Transcript:
            started = time.monotonic()
            try:
                response = await self._http.post(self._url, json=body, headers=self._headers())
            except httpx.TimeoutException as err:
                raise ProviderUnavailableError(
                    f"请求超时（{type(err).__name__}）", provider=self.name, model=role.model
                ) from err
            except httpx.HTTPError as err:
                raise ProviderUnavailableError(
                    f"连接失败（{type(err).__name__}）", provider=self.name, model=role.model
                ) from err
            log_id = response.headers.get("X-Tt-Logid")
            code = response.headers.get("X-Api-Status-Code", "")
            logger.info(
                "火山引擎语音识别响应 http=%s code=%s logid=%s 耗时=%sms",
                response.status_code,
                code,
                log_id,
                int((time.monotonic() - started) * 1000),
            )
            if response.status_code != 200:
                raise self._http_error(response, role.model, log_id)
            if code == STATUS_OK:
                return self._parse(response, role.model, log_id, silent=False)
            if code == STATUS_SILENT:
                return self._parse(response, role.model, log_id, silent=True)
            message = response.headers.get("X-Api-Message", "")
            raise self._status_error(code or "（缺失）", message, role.model, log_id)

        return await call_with_retry(attempt, self._retry, what=f"{self.name}/{role.model} asr")

    async def aclose(self) -> None:
        """关闭 HTTP 连接。"""
        await self._http.aclose()
