"""``openai-completions`` 的对话适配器：流式、非流式（模型层详细设计 §6）。

重试只包住「发出请求 → 拿到第一个 chunk」这一段；流式已经产出过事件之后出错不重试，直接抛
（已经推给用户的文字不能重来）。
"""

import time
from collections.abc import AsyncGenerator
from typing import Any

from openai import AsyncOpenAI, AsyncStream
from openai.types.chat import ChatCompletion, ChatCompletionChunk
from pydantic import BaseModel

from cicada.platform.llm.config import ChatRoleConfig, ProviderConfig
from cicada.platform.llm.errors import ProviderUnavailableError
from cicada.platform.llm.openai_completions.client import http_timeout
from cicada.platform.llm.openai_completions.errors import (
    CAUGHT_ERRORS,
    map_openai_error,
    request_id_from,
)
from cicada.platform.llm.openai_completions.mapping import build_params
from cicada.platform.llm.openai_completions.stream import (
    StreamAssembler,
    message_from_completion,
    normalize_finish_reason,
    usage_from_openai,
)
from cicada.platform.llm.retry import RetryPolicy, call_with_retry
from cicada.platform.llm.types import (
    AssistantMessage,
    ChatEvent,
    ChatRequest,
    ChatResult,
    Completed,
    FinishReason,
)


def _ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _is_empty(message: AssistantMessage) -> bool:
    return not message.content and not message.tool_calls


class OpenAICompletionsChat:
    """一个 provider 的对话调用。"""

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

    def _timeout(self, role: ChatRoleConfig) -> Any:
        return http_timeout(self._config, role.timeout_s)

    def _what(self, role: ChatRoleConfig) -> str:
        return f"{self.name}/{role.model} chat"

    def _unusable(self, role: ChatRoleConfig, request_id: str | None) -> ProviderUnavailableError:
        return ProviderUnavailableError(
            "模型没有返回任何正文或工具调用",
            provider=self.name,
            model=role.model,
            provider_request_id=request_id,
        )

    async def complete(
        self,
        req: ChatRequest,
        role: ChatRoleConfig,
        *,
        output_schema: type[BaseModel] | None = None,
    ) -> ChatResult:
        """非流式调用（结构化输出也走这里；schema 已经写进提示词，这里忽略 ``output_schema``）。"""
        params = build_params(req, role, self._config, stream=False)
        params["timeout"] = self._timeout(role)
        started = time.monotonic()

        async def attempt() -> tuple[ChatCompletion, str | None]:
            try:
                raw = await self._client.chat.completions.with_raw_response.create(**params)
                completion: ChatCompletion = raw.parse()
            except CAUGHT_ERRORS as err:
                raise map_openai_error(err, provider=self.name, model=role.model) from err
            request_id = request_id_from(raw.headers)
            if not completion.choices:
                raise ProviderUnavailableError(
                    "响应里没有 choices",
                    provider=self.name,
                    model=role.model,
                    provider_request_id=request_id,
                )
            choice = completion.choices[0]
            if normalize_finish_reason(choice.finish_reason) == "other" and _is_empty(
                message_from_completion(choice.message)
            ):
                raise self._unusable(role, request_id)
            return completion, request_id

        completion, request_id = await call_with_retry(attempt, self._retry, what=self._what(role))
        choice = completion.choices[0]
        return ChatResult(
            message=message_from_completion(choice.message),
            finish_reason=normalize_finish_reason(choice.finish_reason),
            usage=usage_from_openai(completion.usage),
            provider=self.name,
            model=role.model,
            latency_ms=_ms_since(started),
            provider_request_id=request_id,
        )

    async def _open_stream(
        self, params: dict[str, Any], role: ChatRoleConfig
    ) -> tuple[AsyncStream[ChatCompletionChunk], ChatCompletionChunk | None]:
        """发出请求并取到第一个 chunk（这一段失败可以重试）。"""
        try:
            stream: AsyncStream[ChatCompletionChunk] = await self._client.chat.completions.create(
                **params
            )
        except CAUGHT_ERRORS as err:
            raise map_openai_error(err, provider=self.name, model=role.model) from err
        try:
            first: ChatCompletionChunk | None = await stream.__anext__()
        except StopAsyncIteration:
            first = None
        except CAUGHT_ERRORS as err:
            await stream.close()
            raise map_openai_error(err, provider=self.name, model=role.model) from err
        return stream, first

    async def stream(self, req: ChatRequest, role: ChatRoleConfig) -> AsyncGenerator[ChatEvent]:
        """流式调用；调用方中途停止迭代（例如 SSE 断开）时关闭 HTTP 连接。"""
        params = build_params(req, role, self._config, stream=True)
        params["timeout"] = self._timeout(role)
        started = time.monotonic()
        stream, chunk = await call_with_retry(
            lambda: self._open_stream(params, role), self._retry, what=self._what(role)
        )
        request_id = request_id_from(stream.response.headers)
        assembler = StreamAssembler()
        try:
            while chunk is not None:
                for event in assembler.feed(chunk):
                    yield event
                try:
                    chunk = await stream.__anext__()
                except StopAsyncIteration:
                    chunk = None
        except CAUGHT_ERRORS as err:
            mapped = map_openai_error(err, provider=self.name, model=role.model)
            mapped.provider_request_id = mapped.provider_request_id or request_id
            raise mapped from err
        finally:
            await stream.close()
        message, ready = assembler.finish()
        finish_reason: FinishReason = normalize_finish_reason(assembler.finish_reason)
        if finish_reason == "other" and _is_empty(message):
            raise self._unusable(role, request_id)
        for event in ready:
            yield event
        yield Completed(
            ChatResult(
                message=message,
                finish_reason=finish_reason,
                usage=usage_from_openai(assembler.raw_usage),
                provider=self.name,
                model=role.model,
                latency_ms=_ms_since(started),
                provider_request_id=request_id,
            )
        )

    async def list_models(self) -> list[str] | None:
        """``GET {base_url}/models``。"""
        try:
            return [model.id async for model in self._client.models.list()]
        except CAUGHT_ERRORS as err:
            raise map_openai_error(err, provider=self.name, model=None) from err

    async def aclose(self) -> None:
        """关闭 HTTP 连接。"""
        await self._client.close()
