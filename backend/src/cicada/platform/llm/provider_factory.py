"""按 provider 的 ``api`` 创建适配器实例。

同一个 provider 只建一个连接：``openai-completions`` 的对话和嵌入共用一个 ``AsyncOpenAI``
（``openai-chat-audio`` 的转写也用 ``AsyncOpenAI``）；
``fake`` 的对话、嵌入、转写各一个实例（测试里按 provider 取出来注入脚本）。
"""

from collections.abc import Callable
from datetime import datetime

from openai import AsyncOpenAI

from cicada.platform.llm.config import ProviderConfig
from cicada.platform.llm.fake import (
    FakeChatProvider,
    FakeEmbeddingProvider,
    FakeTranscriptionProvider,
)
from cicada.platform.llm.openai_chat_audio import OpenAIChatAudioASR
from cicada.platform.llm.openai_completions.chat import OpenAICompletionsChat
from cicada.platform.llm.openai_completions.client import create_openai_client
from cicada.platform.llm.openai_completions.embedding import OpenAICompatEmbedding
from cicada.platform.llm.providers import ChatProvider, EmbeddingProvider, TranscriptionProvider
from cicada.platform.llm.retry import RetryPolicy
from cicada.platform.llm.volcengine_asr import VolcengineFlashASR
from cicada.platform.llm.volcengine_asr_realtime import VolcengineRealtimeASR


class DefaultProviderFactory:
    """生产用的适配器工厂。

    Args:
        now: 当前时间（带时区），fake 对话生成提醒时间用。
        retry: 覆盖各 provider 的重试策略（测试里换成不真正等待的 sleep）；None 时按配置。
    """

    def __init__(
        self,
        *,
        now: Callable[[], datetime] | None = None,
        retry: Callable[[ProviderConfig], RetryPolicy] | None = None,
    ) -> None:
        self._now = now
        self._retry = retry
        self._openai: dict[str, AsyncOpenAI] = {}

    def _policy(self, config: ProviderConfig) -> RetryPolicy:
        if self._retry is not None:
            return self._retry(config)
        return RetryPolicy(max_retries=config.max_retries)

    def _client(self, name: str, config: ProviderConfig) -> AsyncOpenAI:
        if name not in self._openai:
            self._openai[name] = create_openai_client(config)
        return self._openai[name]

    def chat(self, name: str, config: ProviderConfig) -> ChatProvider:
        """对话适配器。"""
        if config.api == "fake":
            return FakeChatProvider(name, now=self._now, models=list(config.models))
        if config.api == "openai-completions":
            return OpenAICompletionsChat(
                name, config, self._client(name, config), retry=self._policy(config)
            )
        raise ValueError(f"provider {name} 的 api {config.api} 不能用于对话")

    def embedding(self, name: str, config: ProviderConfig) -> EmbeddingProvider:
        """嵌入适配器。"""
        if config.api == "fake":
            return FakeEmbeddingProvider(name)
        if config.api == "openai-completions":
            return OpenAICompatEmbedding(
                name, config, self._client(name, config), retry=self._policy(config)
            )
        raise ValueError(f"provider {name} 的 api {config.api} 不能用于嵌入")

    def asr(self, name: str, config: ProviderConfig) -> TranscriptionProvider:
        """语音转写适配器。"""
        if config.api == "fake":
            return FakeTranscriptionProvider(name)
        if config.api == "volcengine-asr-realtime":
            return VolcengineRealtimeASR(name, config, retry=self._policy(config))
        if config.api == "volcengine-asr":
            return VolcengineFlashASR(name, config, retry=self._policy(config))
        if config.api == "openai-chat-audio":
            return OpenAIChatAudioASR(
                name, config, self._client(name, config), retry=self._policy(config)
            )
        raise ValueError(f"provider {name} 的 api {config.api} 不能用于语音转写")
