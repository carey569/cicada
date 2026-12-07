"""ModelRouter：按角色绑定、模型信息、每个 provider 的并发上限、关闭。"""

import asyncio
from collections.abc import AsyncGenerator

from pydantic import BaseModel

from cicada.platform.llm.config import ChatRoleConfig, ProviderConfig
from cicada.platform.llm.fake import FakeEmbeddingProvider, FakeTranscriptionProvider
from cicada.platform.llm.providers import ChatProvider, EmbeddingProvider, TranscriptionProvider
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.testing import FAKE_MODELS_CONFIG, fake_model_router
from cicada.platform.llm.types import (
    AssistantMessage,
    CallContext,
    ChatEvent,
    ChatRequest,
    ChatResult,
    Completed,
    TextDelta,
    Usage,
    UserMessage,
)
from cicada.platform.llm.usage import InMemoryUsageRecorder
from tests.llm.support import load

CTX = CallContext(purpose="test.router")


class SlowChat:
    """记录同时在跑的调用数；``release`` 之前每个调用都卡住。"""

    def __init__(self) -> None:
        self.name = "fake"
        self.in_flight = 0
        self.peak = 0
        self.release = asyncio.Event()
        self.closed = False

    def _result(self, role: ChatRoleConfig) -> ChatResult:
        return ChatResult(
            message=AssistantMessage(content="好"),
            finish_reason="stop",
            usage=Usage(),
            provider=self.name,
            model=role.model,
            latency_ms=0,
        )

    async def complete(
        self,
        req: ChatRequest,
        role: ChatRoleConfig,
        *,
        output_schema: type[BaseModel] | None = None,
    ) -> ChatResult:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        await self.release.wait()
        self.in_flight -= 1
        return self._result(role)

    async def stream(self, req: ChatRequest, role: ChatRoleConfig) -> AsyncGenerator[ChatEvent]:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        yield TextDelta("好")
        await self.release.wait()
        self.in_flight -= 1
        yield Completed(self._result(role))

    async def list_models(self) -> list[str] | None:
        return None

    async def aclose(self) -> None:
        self.closed = True


class StubFactory:
    def __init__(self, chat: SlowChat) -> None:
        self.chat_provider = chat

    def chat(self, name: str, config: ProviderConfig) -> ChatProvider:
        return self.chat_provider

    def embedding(self, name: str, config: ProviderConfig) -> EmbeddingProvider:
        return FakeEmbeddingProvider(name)

    def asr(self, name: str, config: ProviderConfig) -> TranscriptionProvider:
        return FakeTranscriptionProvider(name)


def slow_router(max_concurrency: int) -> tuple[ModelRouter, SlowChat]:
    raw = {**FAKE_MODELS_CONFIG}
    raw["providers"] = {"fake": {**FAKE_MODELS_CONFIG["providers"]["fake"]}}
    raw["providers"]["fake"]["max_concurrency"] = max_concurrency
    chat = SlowChat()
    router = ModelRouter(load(raw, {}), InMemoryUsageRecorder(), factory=StubFactory(chat))
    return router, chat


def ask() -> ChatRequest:
    return ChatRequest(messages=(UserMessage("你好"),))


async def test_concurrency_is_limited_per_provider() -> None:
    router, chat = slow_router(2)
    tasks = [
        asyncio.create_task(router.chat(role).complete(ask(), CTX))
        for role in ("agent", "fast", "vision", "reflect")
    ]
    await asyncio.sleep(0.01)
    assert chat.in_flight == 2
    chat.release.set()
    await asyncio.gather(*tasks)
    assert chat.peak == 2
    await router.aclose()
    assert chat.closed


async def test_stream_holds_a_slot_for_the_whole_stream() -> None:
    router, chat = slow_router(1)

    async def consume() -> list[ChatEvent]:
        return [event async for event in router.chat("agent").stream(ask(), CTX)]

    first = asyncio.create_task(consume())
    second = asyncio.create_task(router.chat("fast").complete(ask(), CTX))
    await asyncio.sleep(0.01)
    assert chat.in_flight == 1  # 第二个调用在排队
    chat.release.set()
    events = await first
    await second
    assert isinstance(events[-1], Completed)
    assert chat.peak == 1
    await router.aclose()


async def test_role_binding_and_info() -> None:
    router = fake_model_router()
    agent = router.chat("agent").info
    assert (agent.role, agent.provider, agent.model, agent.thinking) == (
        "agent",
        "fake",
        "fake-chat",
        True,
    )
    assert agent.capabilities.tools is True
    assert router.chat("fast").info.thinking is False
    embedding = router.embedding().info
    assert embedding.dimensions == 1024
    assert embedding.embed_model_id == "fake/fake-embedding@1024"
    assert router.asr().info.model == "fake-asr"
    # 同一个 provider 的几个对话角色共用一个适配器
    assert router.chat_provider("agent") is router.chat_provider("reflect")
