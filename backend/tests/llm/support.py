"""模型层测试的共用构造：DeepSeek / 硅基流动 / 火山引擎 / 火山方舟的配置、不真正等待的重试、SSE 响应体。"""

import json
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any

import httpx

from cicada.platform.llm.config import ModelsConfig, ProviderConfig, parse_models_config
from cicada.platform.llm.provider_factory import DefaultProviderFactory
from cicada.platform.llm.retry import RetryPolicy
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.usage import InMemoryUsageRecorder
from tests.fakes import FakeClock

DEEPSEEK = "https://api.deepseek.com"
SILICONFLOW = "https://api.siliconflow.cn/v1"
VOLC_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash"
VOLC_REALTIME_URL = "wss://openspeech.bytedance.com/api/v3/speech-to-text/realtime"
VOLC_REALTIME_MODEL = "seed-asr-realtime-2.0"
ARK = "https://ark.cn-beijing.volces.com/api/v3"
ARK_MODEL = "doubao-seed-2-0-mini-260428"
ENV = {
    "DEEPSEEK_API_KEY": "sk-deepseek-test",
    "SILICONFLOW_API_KEY": "sk-silicon-test",
    "VENUS_API_KEY": "sk-venus-test",
    "VOLC_ASR_API_KEY": "volc-test-key",
    "ARK_API_KEY": "ark-test-key",
}
# 2026-12-07（周一）10:00 北京时间：DeepSeek 高峰
PEAK_TIME = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
# 2026-12-07（周一）20:00 北京时间：非高峰
OFF_PEAK_TIME = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def raw_config(**overrides: Any) -> dict[str, Any]:
    """和生产 models.yaml 一样的结构（字典形式），测试里按需改。"""
    config: dict[str, Any] = {
        "providers": {
            "deepseek": {
                "api": "openai-completions",
                "base_url": DEEPSEEK,
                "api_key": "${DEEPSEEK_API_KEY}",
                "thinking_style": "deepseek",
                "reasoning_passback": True,
                "max_retries": 2,
                "models": {
                    "deepseek-flash": {
                        "capabilities": {
                            "chat": True,
                            "tools": True,
                            "vision": True,
                            "thinking": True,
                            "json_mode": True,
                        },
                        "pricing": "deepseek-flash",
                    },
                },
            },
            "siliconflow": {
                "api": "openai-completions",
                "base_url": SILICONFLOW,
                "api_key": "${SILICONFLOW_API_KEY}",
                "models": {
                    "Qwen/Qwen3-Embedding-8B": {
                        "capabilities": {"embedding": True},
                        "embedding": {
                            "allowed_dimensions": [512, 1024, 4096],
                            "batch_size": 2,
                        },
                        "pricing": "qwen3-embedding-8b",
                    }
                },
            },
            "volcengine-asr": {
                "api": "volcengine-asr",
                "base_url": VOLC_URL,
                "resource_id": "volc.bigasr.auc_turbo",
                "api_key": "${VOLC_ASR_API_KEY}",
                "models": {
                    "bigmodel": {
                        "capabilities": {"asr": True},
                        "asr": {
                            "formats": ["ogg_opus", "wav", "mp3"],
                            "max_seconds": 7200,
                            "max_bytes": 1000,
                        },
                        "pricing": "volc-asr-flash",
                    }
                },
            },
        },
        "roles": {
            "agent": {
                "provider": "deepseek",
                "model": "deepseek-flash",
                "thinking": True,
                "effort": "high",
                "max_output_tokens": 8192,
            },
            "fast": {"provider": "deepseek", "model": "deepseek-flash"},
            "vision": {"provider": "deepseek", "model": "deepseek-flash"},
            "reflect": {
                "provider": "deepseek",
                "model": "deepseek-flash",
                "thinking": True,
                "effort": "max",
            },
            "embedding": {
                "provider": "siliconflow",
                "model": "Qwen/Qwen3-Embedding-8B",
                "dimensions": 1024,
                "query_instruction": "Given a question, retrieve the user's notes",
            },
            "asr": {"provider": "volcengine-asr", "model": "bigmodel"},
        },
        "pricing": {
            "timezone": "Asia/Shanghai",
            "peak_schedules": {
                "deepseek": [
                    {"days": ["mon", "tue", "wed", "thu", "fri"], "start": "09:00", "end": "12:00"},
                    {"days": ["mon", "tue", "wed", "thu", "fri"], "start": "14:00", "end": "18:00"},
                ]
            },
            "tables": {
                "deepseek-flash": {
                    "unit": "per_million_tokens",
                    "schedule": "deepseek",
                    "off_peak": {"input_cache_hit": 0.02, "input_cache_miss": 1, "output": 4},
                    "peak": {"input_cache_hit": 0.04, "input_cache_miss": 2, "output": 8},
                },
                "qwen3-embedding-8b": {"unit": "per_million_tokens", "flat": {"input": 0.29}},
                "volc-asr-flash": {"unit": "per_audio_hour", "flat": {"audio_hour": 4.5}},
            },
        },
    }
    config.update(overrides)
    return config


def volc_realtime_raw_config(**asr_spec: Any) -> dict[str, Any]:
    """``raw_config()`` 加上豆包实时语音识别 2.0（``volcengine-asr-realtime``），``asr`` 角色改用它。"""
    config = raw_config()
    config["providers"]["volcengine-asr-realtime"] = {
        "api": "volcengine-asr-realtime",
        "base_url": VOLC_REALTIME_URL,
        "api_key": "${VOLC_ASR_API_KEY}",
        "models": {
            VOLC_REALTIME_MODEL: {
                "capabilities": {"asr": True},
                "asr": {
                    "formats": ["ogg_opus", "mp3", "wav"],
                    "max_seconds": 7200,
                    "max_bytes": 1000,
                    "segment_seconds": 300,
                    **asr_spec,
                },
                "pricing": "volc-asr-realtime-2-0",
            }
        },
    }
    config["pricing"]["tables"]["volc-asr-realtime-2-0"] = {
        "unit": "per_audio_hour",
        "flat": {"audio_hour": 1},
    }
    config["roles"]["asr"] = {
        "provider": "volcengine-asr-realtime",
        "model": VOLC_REALTIME_MODEL,
    }
    return config


def ark_raw_config(**asr_spec: Any) -> dict[str, Any]:
    """``raw_config()`` 加上火山方舟（``openai-chat-audio``），``asr`` 角色改用它。

    ``asr_spec`` 覆盖模型的 ``asr`` 声明（默认 mp3 / wav、单次 1200 秒、1000 字节、切段 300 秒）。
    """
    config = raw_config()
    config["providers"]["ark"] = {
        "api": "openai-chat-audio",
        "base_url": ARK,
        "api_key": "${ARK_API_KEY}",
        "extra_body": {"thinking": {"type": "disabled"}},
        "models": {
            ARK_MODEL: {
                "capabilities": {"asr": True},
                "asr": {
                    "formats": ["mp3", "wav"],
                    "max_seconds": 1200,
                    "max_bytes": 1000,
                    "segment_seconds": 300,
                    **asr_spec,
                },
                "pricing": "ark-doubao-seed-2-0-mini",
            }
        },
    }
    config["pricing"]["tables"]["ark-doubao-seed-2-0-mini"] = {
        "unit": "per_million_tokens",
        "flat": {"input": 0.2, "output": 2},
    }
    config["roles"]["asr"] = {"provider": "ark", "model": ARK_MODEL}
    return config


def load(
    raw: Mapping[str, Any] | None = None, env: Mapping[str, str] | None = None
) -> ModelsConfig:
    """校验配置（默认用 ``raw_config()`` 和 ``ENV``）。"""
    return parse_models_config(dict(raw or raw_config()), dict(ENV if env is None else env)).config


class SleepRecorder:
    """记录重试等待时间、不真正等待的 sleep。"""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def make_router(
    config: ModelsConfig | None = None,
    *,
    clock: FakeClock | None = None,
    sleep: SleepRecorder | None = None,
    recorder: InMemoryUsageRecorder | None = None,
) -> ModelRouter:
    """用真实适配器（HTTP 由 respx 拦截）的路由；重试不真正等待、没有抖动。"""
    sleeper = sleep or SleepRecorder()
    clock = clock or FakeClock(PEAK_TIME)

    def policy(provider: ProviderConfig) -> RetryPolicy:
        return RetryPolicy(max_retries=provider.max_retries, sleep=sleeper, jitter=lambda: 0.0)

    return ModelRouter(
        config or load(),
        recorder or InMemoryUsageRecorder(),
        clock=clock,
        factory=DefaultProviderFactory(now=clock.now, retry=policy),
    )


def completion(
    content: str | None = "你好",
    *,
    reasoning: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    finish_reason: str = "stop",
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """非流式响应体。"""
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "id": "cmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "deepseek-flash",
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": usage
        or {
            "prompt_tokens": 1000,
            "completion_tokens": 200,
            "total_tokens": 1200,
            "prompt_cache_hit_tokens": 800,
            "prompt_cache_miss_tokens": 200,
        },
    }


def chunk(
    delta: dict[str, Any] | None = None,
    *,
    finish_reason: str | None = None,
    usage: dict[str, Any] | None = None,
    choices: bool = True,
) -> dict[str, Any]:
    """一个流式 chunk。"""
    body: dict[str, Any] = {
        "id": "cmpl-1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "deepseek-flash",
        "choices": (
            [{"index": 0, "delta": delta or {}, "finish_reason": finish_reason}] if choices else []
        ),
    }
    if usage is not None:
        body["usage"] = usage
    return body


def sse_body(chunks: list[dict[str, Any]], *, done: bool = True) -> bytes:
    """SSE 响应体（``data: {...}`` + ``data: [DONE]``）。"""
    lines = [f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks]
    if done:
        lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def sse_response(chunks: list[dict[str, Any]], **headers: str) -> httpx.Response:
    """流式响应。"""
    return httpx.Response(
        200,
        content=sse_body(chunks),
        headers={"content-type": "text/event-stream", **headers},
    )


class BrokenStream(httpx.AsyncByteStream):
    """先发一段数据，然后连接断开。"""

    def __init__(self, first: bytes) -> None:
        self._first = first

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._first
        raise httpx.ReadError("连接被重置")

    async def aclose(self) -> None:
        return None


def request_json(request: httpx.Request) -> dict[str, Any]:
    """请求体（JSON）。"""
    body: dict[str, Any] = json.loads(request.content)
    return body
