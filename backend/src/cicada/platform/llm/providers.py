"""适配器接口：每种 ``api`` 实现其中一个或几个。

``ModelRouter`` 在它们外面统一做能力检查、并发控制、记账和健康状态；适配器只负责协议翻译、
超时和重试（重试只包住「发出请求 → 拿到第一个增量」这一段）。
"""

from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

from cicada.platform.llm.config import AsrRoleConfig, ChatRoleConfig, EmbeddingRoleConfig
from cicada.platform.llm.types import (
    AudioFormat,
    ChatEvent,
    ChatRequest,
    ChatResult,
    Transcript,
    Usage,
)


@dataclass(frozen=True)
class EmbeddingBatch:
    """一次嵌入请求的结果（向量顺序与输入一致）。"""

    vectors: list[list[float]]
    usage: Usage
    provider_request_id: str | None = None


class ChatProvider(Protocol):
    """对话适配器。"""

    name: str
    """provider 名（``models.yaml`` 里的键）。"""

    def stream(self, req: ChatRequest, role: ChatRoleConfig) -> AsyncGenerator[ChatEvent]:
        """流式调用：依次产出增量事件，最后一个是 ``Completed``。"""
        ...

    async def complete(
        self,
        req: ChatRequest,
        role: ChatRoleConfig,
        *,
        output_schema: type[BaseModel] | None = None,
    ) -> ChatResult:
        """非流式调用。``finish_reason`` 原样返回（``length`` 等由路由层决定怎么处理）。

        Args:
            req: 请求。
            role: 角色配置。
            output_schema: 结构化输出时调用方期望的模型（真实服务忽略它，schema 已写进提示词；
                fake 用它生成合法实例）。
        """
        ...

    async def list_models(self) -> list[str] | None:
        """服务端可用的模型名；不支持列出时返回 None。"""
        ...

    async def aclose(self) -> None:
        """关闭连接。"""
        ...


class EmbeddingProvider(Protocol):
    """嵌入适配器。"""

    name: str

    async def embed(
        self, texts: Sequence[str], role: EmbeddingRoleConfig, *, is_query: bool
    ) -> EmbeddingBatch:
        """一次请求嵌入一批文本（分批由路由层做）。``is_query`` 时按模型要求加查询说明。"""
        ...

    async def aclose(self) -> None:
        """关闭连接。"""
        ...


class TranscriptionProvider(Protocol):
    """语音转写适配器。"""

    name: str

    async def transcribe(self, audio: bytes, fmt: AudioFormat, role: AsrRoleConfig) -> Transcript:
        """转写一段音频。"""
        ...

    async def aclose(self) -> None:
        """关闭连接。"""
        ...
