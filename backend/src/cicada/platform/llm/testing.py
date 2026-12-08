"""测试替身的组装入口：各领域的适配器测试用，不读文件、不连数据库、不联网。

用法::

    from cicada.platform.llm.testing import fake_chat, fake_model_router, usage_of
    from cicada.platform.llm.fake import make_tool_call

    router = fake_model_router()  # 全部角色用 fake，用量记在内存里
    fake_chat(router).script(
        [
            make_tool_call("search_records", {"query": "跑步"}),
            "根据记录 [#12]，你上周跑了 3 次。",
        ]
    )
    model = router.chat("agent")  # 交给本领域的适配器
    ...
    assert fake_chat(router).calls[1].request.messages[-1]  # 断言收到的请求
    assert usage_of(router).calls[0].purpose == "assistant.step"
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from cicada.platform.clock import Clock
from cicada.platform.llm.config import parse_models_config
from cicada.platform.llm.fake import (
    FakeChatProvider,
    FakeEmbeddingProvider,
    FakeTranscriptionProvider,
)
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.types import ChatRoleName
from cicada.platform.llm.usage import InMemoryUsageRecorder, UsageRecorder

FAKE_MODELS_CONFIG: Mapping[str, Any] = {
    "providers": {
        "fake": {
            "api": "fake",
            "models": {
                "fake-chat": {
                    "capabilities": {
                        "chat": True,
                        "tools": True,
                        "vision": True,
                        "thinking": True,
                        "json_mode": True,
                    },
                },
                "fake-embedding": {
                    "capabilities": {"embedding": True},
                    "embedding": {"allowed_dimensions": [1024], "batch_size": 16},
                },
                "fake-asr": {
                    "capabilities": {"asr": True},
                    "asr": {
                        "formats": ["mp3", "wav", "ogg_opus"],
                        "max_seconds": 1200,
                        "max_bytes": 104857600,
                        "segment_seconds": 300,
                    },
                },
            },
        }
    },
    "roles": {
        "agent": {"provider": "fake", "model": "fake-chat", "thinking": True, "effort": "high"},
        "fast": {"provider": "fake", "model": "fake-chat"},
        "vision": {"provider": "fake", "model": "fake-chat"},
        "reflect": {"provider": "fake", "model": "fake-chat", "thinking": True, "effort": "max"},
        "embedding": {
            "provider": "fake",
            "model": "fake-embedding",
            "dimensions": 1024,
            "query_instruction": "Given a question, retrieve the user's notes that answer it",
        },
        "asr": {"provider": "fake", "model": "fake-asr"},
    },
}
"""与 ``config/models.fake.yaml`` 的角色和能力一致（不含价格表，费用记 0）。"""


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def fake_model_router(
    *,
    clock: Clock | None = None,
    now: datetime | None = None,
    recorder: UsageRecorder | None = None,
) -> ModelRouter:
    """全部角色都用 fake provider 的 ``ModelRouter``。

    Args:
        clock: 有 ``now()`` 方法的时钟（如 ``tests.fakes.FakeClock``）；决定提醒时间和记账时间。
        now: 不传 clock 时可以给一个固定时间。
        recorder: 用量记录器；None 时用 ``InMemoryUsageRecorder``（用 ``usage_of(router)`` 取）。
    """
    if clock is None and now is not None:
        clock = _FixedClock(now)
    config = parse_models_config(dict(FAKE_MODELS_CONFIG), environ={}).config
    return ModelRouter(config, recorder or InMemoryUsageRecorder(), clock=clock)


def fake_chat(router: ModelRouter, role: ChatRoleName = "agent") -> FakeChatProvider:
    """取对话角色背后的 ``FakeChatProvider``（同一个 provider 的几个角色共用，脚本也共用）。"""
    provider = router.chat_provider(role)
    if not isinstance(provider, FakeChatProvider):
        raise TypeError(f"角色 {role} 用的不是 fake provider：{type(provider).__name__}")
    return provider


def fake_embedding(router: ModelRouter) -> FakeEmbeddingProvider:
    """取嵌入角色背后的 ``FakeEmbeddingProvider``。"""
    provider = router.embedding_provider()
    if not isinstance(provider, FakeEmbeddingProvider):
        raise TypeError(f"嵌入角色用的不是 fake provider：{type(provider).__name__}")
    return provider


def fake_asr(router: ModelRouter) -> FakeTranscriptionProvider:
    """取语音角色背后的 ``FakeTranscriptionProvider``。"""
    provider = router.asr_provider()
    if not isinstance(provider, FakeTranscriptionProvider):
        raise TypeError(f"语音角色用的不是 fake provider：{type(provider).__name__}")
    return provider


def usage_of(router: ModelRouter) -> InMemoryUsageRecorder:
    """``fake_model_router()`` 默认的内存记录器。"""
    recorder = router.usage_recorder
    if not isinstance(recorder, InMemoryUsageRecorder):
        raise TypeError(f"用量记录器不是 InMemoryUsageRecorder：{type(recorder).__name__}")
    return recorder
