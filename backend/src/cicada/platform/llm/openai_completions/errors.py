"""把 openai SDK 和 httpx 的异常转换成模型层异常。"""

import email.utils
from collections.abc import Mapping
from datetime import UTC, datetime

import httpx
import openai

from cicada.platform.llm.errors import (
    BadRequestError,
    ContextTooLongError,
    LLMError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderUnavailableError,
    RateLimitedError,
)

_MESSAGE_LIMIT = 500
REQUEST_ID_HEADERS = ("x-request-id", "x-ds-trace-id", "x-siliconcloud-trace-id", "x-trace-id")
"""服务商返回的请求 ID 可能出现的响应头（按顺序取第一个）。"""


def request_id_from(headers: Mapping[str, str] | None) -> str | None:
    """从响应头取服务商的请求 ID。"""
    if headers is None:
        return None
    for name in REQUEST_ID_HEADERS:
        value = headers.get(name)
        if value:
            return value
    return None


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """解析 ``Retry-After``：秒数或 HTTP 日期；解析不了返回 None。"""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


def _summary(err: BaseException) -> str:
    text = getattr(err, "message", None) or str(err) or type(err).__name__
    return f"{type(err).__name__}: {text}"[:_MESSAGE_LIMIT]


_CONTEXT_LENGTH_MARKERS = (
    "context_length_exceeded",
    "maximum context length",
    "context length",
    "context window",
    "too many tokens",
    "prompt is too long",
    "上下文长度",
)


def is_context_length_error(err: "openai.APIStatusError") -> bool:
    """400 响应是不是「输入超过上下文长度」（按错误码和常见措辞判断，大小写不敏感）。"""
    body = err.body if isinstance(err.body, dict) else {}
    inner = body.get("error", body)
    code = str(inner.get("code") or "") if isinstance(inner, dict) else ""
    text = f"{code} {getattr(err, 'message', '')} {err}".lower()
    return any(marker in text for marker in _CONTEXT_LENGTH_MARKERS)


def map_openai_error(err: BaseException, *, provider: str, model: str | None) -> LLMError:
    """把一个 SDK / httpx 异常转换成对应的 ``LLMError``（调用方 ``raise ... from err``）。"""
    if isinstance(err, openai.APIStatusError):
        status = err.status_code
        headers = err.response.headers
        request_id = request_id_from(headers)
        message = _summary(err)
        if status == 429:
            return RateLimitedError(
                message,
                provider=provider,
                model=model,
                status=status,
                provider_request_id=request_id,
                retry_after=parse_retry_after(headers.get("retry-after")),
            )
        error_type: type[LLMError] = ProviderUnavailableError
        if status in (401, 402, 403):
            error_type = ProviderAuthError
        elif status == 404:
            error_type = ModelNotFoundError
        elif 400 <= status < 500:
            error_type = ContextTooLongError if is_context_length_error(err) else BadRequestError
        return error_type(
            message, provider=provider, model=model, status=status, provider_request_id=request_id
        )
    if isinstance(err, openai.APITimeoutError | httpx.TimeoutException):
        return ProviderUnavailableError(
            f"请求超时（{_summary(err)}）", provider=provider, model=model
        )
    if isinstance(err, openai.APIConnectionError | httpx.TransportError):
        return ProviderUnavailableError(
            f"连接失败（{_summary(err)}）", provider=provider, model=model
        )
    return ProviderUnavailableError(_summary(err), provider=provider, model=model)


CAUGHT_ERRORS: tuple[type[BaseException], ...] = (openai.OpenAIError, httpx.HTTPError)
"""适配器里要捕获并转换的异常类型。"""
