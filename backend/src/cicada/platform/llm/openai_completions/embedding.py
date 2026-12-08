"""OpenAI 兼容的 ``/embeddings`` 调用（模型层详细设计 §7）。

- 模型声明了 ``allowed_dimensions`` 时发送 ``dimensions``（例如 Venus 上的 qwen/text-embedding-v4、硅基流动的 Qwen3-Embedding-8B 都取 1024）。
- Qwen3-Embedding 区分查询和文档：查询拼成 ``Instruct: {说明}\\nQuery:{文本}``，文档原样发送。
- 分批、截断、维度检查在路由层做；这里一次请求一批，结果按响应里的 ``index`` 排序。
"""

from collections.abc import Sequence
from typing import Any

from openai import AsyncOpenAI
from openai.types import CreateEmbeddingResponse

from cicada.platform.llm.config import EmbeddingRoleConfig, EmbeddingSpec, ProviderConfig
from cicada.platform.llm.errors import ProviderUnavailableError
from cicada.platform.llm.openai_completions.client import http_timeout
from cicada.platform.llm.openai_completions.errors import (
    CAUGHT_ERRORS,
    map_openai_error,
    request_id_from,
)
from cicada.platform.llm.providers import EmbeddingBatch
from cicada.platform.llm.retry import RetryPolicy, call_with_retry
from cicada.platform.llm.types import Usage


def format_query(instruction: str, text: str) -> str:
    """Qwen3-Embedding 官方的查询格式。"""
    return f"Instruct: {instruction}\nQuery:{text}"


class OpenAICompatEmbedding:
    """一个 provider 的嵌入调用。"""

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

    async def embed(
        self, texts: Sequence[str], role: EmbeddingRoleConfig, *, is_query: bool
    ) -> EmbeddingBatch:
        """一次请求嵌入一批文本。"""
        spec = self._config.models[role.model].embedding or EmbeddingSpec()
        inputs = [format_query(role.query_instruction, t) if is_query else t for t in texts]
        params: dict[str, Any] = {
            "model": role.model,
            "input": inputs,
            "encoding_format": "float",
            "timeout": http_timeout(self._config),
        }
        if spec.allowed_dimensions:
            params["dimensions"] = role.dimensions

        async def attempt() -> EmbeddingBatch:
            try:
                raw = await self._client.embeddings.with_raw_response.create(**params)
                response: CreateEmbeddingResponse = raw.parse()
            except CAUGHT_ERRORS as err:
                raise map_openai_error(err, provider=self.name, model=role.model) from err
            request_id = request_id_from(raw.headers)
            data = sorted(response.data, key=lambda item: item.index)
            if len(data) != len(inputs):
                raise ProviderUnavailableError(
                    f"返回了 {len(data)} 个向量，请求了 {len(inputs)} 条",
                    provider=self.name,
                    model=role.model,
                    provider_request_id=request_id,
                )
            usage = response.usage
            return EmbeddingBatch(
                vectors=[list(item.embedding) for item in data],
                usage=Usage(input_tokens=usage.prompt_tokens if usage is not None else None),
                provider_request_id=request_id,
            )

        return await call_with_retry(attempt, self._retry, what=f"{self.name}/{role.model} embed")

    async def aclose(self) -> None:
        """关闭 HTTP 连接。"""
        await self._client.close()
