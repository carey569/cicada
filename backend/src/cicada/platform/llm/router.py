"""``ModelRouter``：按角色取「绑定了角色的模型」（模型层详细设计 §5）。

业务适配器只接触这里返回的 ``ChatModel`` / ``EmbeddingModel`` / ``TranscriptionModel``，拿不到 provider
和模型名，也不能临时换模型。每个绑定模型内部都是同一个包装顺序：

    能力检查 → 获取 provider 的并发信号量 → 调用适配器（含重试）→ 记录 llm_calls → 返回 / 抛异常

每次真实调用的成功或失败也会更新 ``ModelHealth``。
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Callable, Coroutine, Sequence
from contextlib import aclosing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.clock import Clock, SystemClock
from cicada.platform.llm.checks import check_audio_input, check_chat_request
from cicada.platform.llm.config import (
    AsrRoleConfig,
    ChatRoleConfig,
    EmbeddingRoleConfig,
    EmbeddingSpec,
    ModelsConfig,
    ModelSpec,
    ProviderConfig,
    load_models_config,
)
from cicada.platform.llm.errors import (
    BadRequestError,
    CapabilityError,
    ContentRefusedError,
    LLMError,
    ModelNotFoundError,
    OutputTruncatedError,
    ProviderAuthError,
    ProviderUnavailableError,
    RateLimitedError,
    StructuredOutputError,
)
from cicada.platform.llm.health import ModelHealth, RoleStatus
from cicada.platform.llm.pricing import ZERO, CallKind, PriceBook
from cicada.platform.llm.provider_factory import DefaultProviderFactory
from cicada.platform.llm.providers import ChatProvider, EmbeddingProvider, TranscriptionProvider
from cicada.platform.llm.structured import parse_output, retry_request, with_json_instructions
from cicada.platform.llm.types import (
    CHAT_ROLES,
    AudioFormat,
    AudioInputSpec,
    CallContext,
    ChatEvent,
    ChatRequest,
    ChatResult,
    ChatRoleName,
    Completed,
    ModelInfo,
    RoleName,
    Transcript,
    Usage,
)
from cicada.platform.llm.usage import LlmCall, SqlUsageRecorder, UsageRecorder
from cicada.platform.logging import current_request_id

logger = logging.getLogger(__name__)

EMBED_MAX_CHARS = 8000
"""单条超过这么多字符时截断并告警（分块由 records 负责，正常远小于这个值）。"""
CANCELLED = "CANCELLED"


class ProviderFactory(Protocol):
    """创建适配器（测试可以替换）。"""

    def chat(self, name: str, config: ProviderConfig) -> ChatProvider:
        """对话适配器。"""
        ...

    def embedding(self, name: str, config: ProviderConfig) -> EmbeddingProvider:
        """嵌入适配器。"""
        ...

    def asr(self, name: str, config: ProviderConfig) -> TranscriptionProvider:
        """语音转写适配器。"""
        ...


def _ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _status_for_error(err: BaseException) -> RoleStatus | None:
    """真实调用失败时角色状态怎么变；None 表示和配置无关的错误，不改状态。"""
    if isinstance(err, ProviderAuthError):
        return "auth_failed"
    if isinstance(err, ModelNotFoundError):
        return "model_missing"
    if isinstance(err, ProviderUnavailableError | RateLimitedError):
        return "unreachable"
    return None


def _error_text(err: BaseException) -> str:
    if isinstance(err, LLMError):
        return f"{type(err).__name__}: {err.message}"
    return type(err).__name__


class _Ledger:
    """记账和健康状态：每个绑定模型共用。"""

    def __init__(
        self, recorder: UsageRecorder, health: ModelHealth, prices: PriceBook, clock: Clock
    ) -> None:
        self.recorder = recorder
        self.health = health
        self.prices = prices
        self.clock = clock
        self._background: set[asyncio.Task[None]] = set()

    def call(
        self,
        *,
        kind: CallKind,
        role: RoleName,
        provider: str,
        model: str,
        ctx: CallContext,
        started_at: datetime,
        latency_ms: int,
        error: BaseException | None = None,
        cancelled: bool = False,
        usage: Usage | None = None,
        audio_ms: int | None = None,
        finish_reason: str | None = None,
        ttft_ms: int | None = None,
        provider_request_id: str | None = None,
    ) -> LlmCall:
        """组装一行 ``llm_calls``。"""
        ok = error is None and not cancelled
        peak = self.prices.is_peak(provider, model, started_at)
        cost = (
            self.prices.cost(provider, model, kind, peak=peak, usage=usage, audio_ms=audio_ms)
            if ok
            else ZERO
        )
        if error is not None and provider_request_id is None and isinstance(error, LLMError):
            provider_request_id = error.provider_request_id
        usage = usage if ok else None
        return LlmCall(
            kind=kind,
            role=role,
            purpose=ctx.purpose,
            provider=provider,
            model=model,
            status="ok" if ok else "error",
            latency_ms=latency_ms,
            peak=peak,
            created_at=started_at.astimezone(UTC),
            cost_cny=cost,
            conversation_id=ctx.conversation_id,
            turn_id=ctx.turn_id,
            step=ctx.step,
            subject_type=ctx.subject_type,
            subject_id=ctx.subject_id,
            finish_reason=finish_reason if ok else None,
            input_tokens=usage.input_tokens if usage else None,
            cache_hit_tokens=usage.cache_hit_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            reasoning_tokens=usage.reasoning_tokens if usage else None,
            audio_ms=audio_ms if ok else None,
            ttft_ms=ttft_ms,
            request_id=current_request_id(),
            provider_request_id=provider_request_id,
            error_code=CANCELLED if cancelled else (type(error).__name__ if error else None),
            error=None if error is None else _error_text(error),
        )

    async def record(self, call: LlmCall) -> None:
        """记一条（记录器自己吞掉失败）。"""
        await self.recorder.record(call)

    def record_later(self, call: LlmCall) -> None:
        """调用被取消时用：在独立任务里记账（当前任务可能被反复取消，不能再 await）。"""
        self._spawn(self.recorder.record(call))

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def on_success(self, role: RoleName) -> None:
        """真实调用成功。"""
        self.health.set(role, "ok")

    def on_error(self, role: RoleName, err: BaseException) -> None:
        """真实调用失败。"""
        status = _status_for_error(err)
        if status is not None:
            self.health.set(role, status, _error_text(err)[:300])

    async def drain(self) -> None:
        """等待后台的记账任务写完。"""
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)


class ChatModel:
    """绑定一个对话角色的模型。只在事件循环里用。"""

    def __init__(
        self,
        role: ChatRoleName,
        config: ChatRoleConfig,
        spec: ModelSpec,
        provider: ChatProvider,
        semaphore: asyncio.Semaphore,
        ledger: _Ledger,
    ) -> None:
        self._role: ChatRoleName = role
        self._config = config
        self._spec = spec
        self._provider = provider
        self._semaphore = semaphore
        self._ledger = ledger
        self._info = ModelInfo(
            role=role,
            provider=config.provider,
            model=config.model,
            capabilities=spec.capabilities.to_neutral(),
            thinking=config.thinking,
        )

    @property
    def info(self) -> ModelInfo:
        """provider、模型名、能力（供写入 ``conversations.provider/model``）。"""
        return self._info

    def _check(self, req: ChatRequest) -> None:
        check_chat_request(
            req, self._info.capabilities, provider=self._config.provider, model=self._config.model
        )

    def _make_call(
        self, ctx: CallContext, started_at: datetime, t0: float, **kwargs: Any
    ) -> LlmCall:
        return self._ledger.call(
            kind="chat",
            role=self._role,
            provider=self._config.provider,
            model=self._config.model,
            ctx=ctx,
            started_at=started_at,
            latency_ms=_ms_since(t0),
            **kwargs,
        )

    async def stream(self, req: ChatRequest, ctx: CallContext) -> AsyncGenerator[ChatEvent]:
        """流式调用：依次产出 ``ReasoningDelta`` / ``TextDelta`` / ``ToolCallStarted`` /
        ``ToolCallReady``，最后一个是 ``Completed``。

        ``finish_reason = length`` 时不抛异常，正常返回 ``Completed``，由调用方决定怎么处理。
        调用方中途停止时请关闭生成器（``contextlib.aclosing``），会关闭 HTTP 连接并按
        ``CANCELLED`` 记账。

        Raises:
            LLMError: 能力检查不通过、调用失败。
        """
        self._check(req)
        async with self._semaphore:
            started_at = self._ledger.clock.now()
            t0 = time.monotonic()
            ttft_ms: int | None = None
            recorded = False
            try:
                async with aclosing(self._provider.stream(req, self._config)) as events:
                    async for event in events:
                        if isinstance(event, Completed):
                            # 先记账再交出最后一个事件：调用方拿到 Completed 后直接停止迭代也不会记成取消
                            result = event.result
                            await self._ledger.record(
                                self._make_call(
                                    ctx,
                                    started_at,
                                    t0,
                                    usage=result.usage,
                                    finish_reason=result.finish_reason,
                                    ttft_ms=ttft_ms,
                                    provider_request_id=result.provider_request_id,
                                )
                            )
                            recorded = True
                            self._ledger.on_success(self._role)
                        elif ttft_ms is None:
                            ttft_ms = _ms_since(t0)
                        yield event
                if not recorded:
                    raise ProviderUnavailableError(
                        "流式响应没有结束事件",
                        provider=self._config.provider,
                        model=self._config.model,
                    )
            except (asyncio.CancelledError, GeneratorExit):
                if not recorded:
                    self._ledger.record_later(
                        self._make_call(ctx, started_at, t0, cancelled=True, ttft_ms=ttft_ms)
                    )
                raise
            except Exception as err:
                if not recorded:
                    self._ledger.on_error(self._role, err)
                    await self._ledger.record(
                        self._make_call(ctx, started_at, t0, error=err, ttft_ms=ttft_ms)
                    )
                raise

    async def _complete_once(
        self, req: ChatRequest, ctx: CallContext, output_schema: type[BaseModel] | None = None
    ) -> ChatResult:
        async with self._semaphore:
            started_at = self._ledger.clock.now()
            t0 = time.monotonic()
            try:
                result = await self._provider.complete(
                    req, self._config, output_schema=output_schema
                )
            except asyncio.CancelledError:
                self._ledger.record_later(self._make_call(ctx, started_at, t0, cancelled=True))
                raise
            except Exception as err:
                self._ledger.on_error(self._role, err)
                await self._ledger.record(self._make_call(ctx, started_at, t0, error=err))
                raise
        await self._ledger.record(
            self._make_call(
                ctx,
                started_at,
                t0,
                usage=result.usage,
                finish_reason=result.finish_reason,
                provider_request_id=result.provider_request_id,
            )
        )
        self._ledger.on_success(self._role)
        return result

    def _refused(self, result: ChatResult) -> ContentRefusedError:
        return ContentRefusedError(
            "模型拒绝回答（content_filter）",
            provider=result.provider,
            model=result.model,
            provider_request_id=result.provider_request_id,
        )

    async def complete(self, req: ChatRequest, ctx: CallContext) -> ChatResult:
        """非流式调用。

        Raises:
            OutputTruncatedError: ``finish_reason = length``。
            ContentRefusedError: ``finish_reason = content_filter``。
            LLMError: 其它失败。
        """
        self._check(req)
        result = await self._complete_once(req, ctx)
        if result.finish_reason == "length":
            raise OutputTruncatedError(
                "输出被截断（超过了最大输出长度）",
                provider=result.provider,
                model=result.model,
                provider_request_id=result.provider_request_id,
            )
        if result.finish_reason == "content_filter":
            raise self._refused(result)
        return result

    async def structured[M: BaseModel](
        self, req: ChatRequest, schema: type[M], ctx: CallContext
    ) -> M:
        """结构化输出：schema 写进提示词 → JSON 模式 → 校验；不合格时带上错误说明重试一次。

        ``schema`` 是调用方适配器定义的 Pydantic 模型，建议提供 ``json_example()`` 类方法返回合法样例
        （没有时自动生成）。不支持流式；两次调用都记账。

        Raises:
            StructuredOutputError: 两次输出都不合格（``retryable = False``）。
            ContentRefusedError: 模型拒绝回答。
            LLMError: 其它失败。
        """
        first_req = with_json_instructions(req, schema)
        self._check(first_req)
        result = await self._complete_once(first_req, ctx, schema)
        if result.finish_reason == "content_filter":
            raise self._refused(result)
        parsed, problem = parse_output(result, schema)
        if parsed is not None:
            return parsed
        logger.warning(
            "结构化输出不合格，重试一次（%s %s）：%s", self._role, ctx.purpose, problem[:200]
        )
        result = await self._complete_once(retry_request(first_req, result, problem), ctx, schema)
        if result.finish_reason == "content_filter":
            raise self._refused(result)
        parsed, problem = parse_output(result, schema)
        if parsed is not None:
            return parsed
        raise StructuredOutputError(
            f"结构化输出两次都不合格：{problem[:300]}",
            provider=result.provider,
            model=result.model,
            raw=result.message.content,
            errors=problem,
        )


class EmbeddingModel:
    """绑定嵌入角色的模型。"""

    def __init__(
        self,
        config: EmbeddingRoleConfig,
        spec: ModelSpec,
        provider: EmbeddingProvider,
        semaphore: asyncio.Semaphore,
        ledger: _Ledger,
    ) -> None:
        self._config = config
        self._spec = spec.embedding or EmbeddingSpec()
        self._provider = provider
        self._semaphore = semaphore
        self._ledger = ledger
        self._info = ModelInfo(
            role="embedding",
            provider=config.provider,
            model=config.model,
            capabilities=spec.capabilities.to_neutral(),
            dimensions=config.dimensions,
        )

    @property
    def info(self) -> ModelInfo:
        """含 ``dimensions``；``info.embed_model_id`` 形如 ``venus/qwen/text-embedding-v4@1024``。"""
        return self._info

    def _prepare(self, text: str) -> str:
        if not text.strip():
            raise BadRequestError(
                "不能嵌入空字符串", provider=self._config.provider, model=self._config.model
            )
        if len(text) > EMBED_MAX_CHARS:
            logger.warning("嵌入文本 %s 字符，截断到 %s", len(text), EMBED_MAX_CHARS)
            return text[:EMBED_MAX_CHARS]
        return text

    async def _embed(
        self, batch: list[str], ctx: CallContext, *, is_query: bool
    ) -> list[list[float]]:
        async with self._semaphore:
            started_at = self._ledger.clock.now()
            t0 = time.monotonic()
            common: dict[str, Any] = {
                "kind": "embedding",
                "role": "embedding",
                "provider": self._config.provider,
                "model": self._config.model,
                "ctx": ctx,
                "started_at": started_at,
            }
            try:
                result = await self._provider.embed(batch, self._config, is_query=is_query)
            except asyncio.CancelledError:
                self._ledger.record_later(
                    self._ledger.call(**common, latency_ms=_ms_since(t0), cancelled=True)
                )
                raise
            except Exception as err:
                self._ledger.on_error("embedding", err)
                await self._ledger.record(
                    self._ledger.call(**common, latency_ms=_ms_since(t0), error=err)
                )
                raise
        await self._ledger.record(
            self._ledger.call(
                **common,
                latency_ms=_ms_since(t0),
                usage=result.usage,
                provider_request_id=result.provider_request_id,
            )
        )
        bad = [len(v) for v in result.vectors if len(v) != self._config.dimensions]
        if bad:
            detail = f"返回 {bad[0]} 维，配置要求 {self._config.dimensions} 维"
            self._ledger.health.set("embedding", "dimension_mismatch", detail)
            raise CapabilityError(
                f"嵌入维度不符：{detail}", provider=self._config.provider, model=self._config.model
            )
        self._ledger.on_success("embedding")
        return result.vectors

    async def embed_documents(self, texts: Sequence[str], ctx: CallContext) -> list[list[float]]:
        """嵌入文档（原样发送）。按模型的 ``batch_size`` 分批串行请求，每批记一条账；结果与输入顺序一致。

        Raises:
            BadRequestError: 有空字符串。
            CapabilityError: 返回的维度不等于配置。
            LLMError: 其它失败。
        """
        prepared = [self._prepare(t) for t in texts]
        vectors: list[list[float]] = []
        size = self._spec.batch_size
        for start in range(0, len(prepared), size):
            vectors += await self._embed(prepared[start : start + size], ctx, is_query=False)
        return vectors

    async def embed_query(self, text: str, ctx: CallContext) -> list[float]:
        """嵌入查询（按模型要求加上查询说明）。"""
        return (await self._embed([self._prepare(text)], ctx, is_query=True))[0]


class TranscriptionModel:
    """绑定语音转写角色的模型。"""

    def __init__(
        self,
        config: AsrRoleConfig,
        spec: ModelSpec,
        provider: TranscriptionProvider,
        semaphore: asyncio.Semaphore,
        ledger: _Ledger,
    ) -> None:
        self._config = config
        self._spec = spec
        self._provider = provider
        self._semaphore = semaphore
        self._ledger = ledger
        self._info = ModelInfo(
            role="asr",
            provider=config.provider,
            model=config.model,
            capabilities=spec.capabilities.to_neutral(),
        )
        limits = spec.asr
        self._input_spec = (
            AudioInputSpec(
                formats=tuple(limits.formats),
                max_seconds=limits.max_seconds,
                max_bytes=limits.max_bytes,
                segment_seconds=limits.segment_seconds,
            )
            if limits is not None
            else AudioInputSpec(formats=("ogg_opus", "wav", "mp3"))
        )

    @property
    def info(self) -> ModelInfo:
        """provider、模型名。"""
        return self._info

    @property
    def input_spec(self) -> AudioInputSpec:
        """模型对输入音频的要求：格式（按优先顺序）、单次上限、建议的切段长度。"""
        return self._input_spec

    async def transcribe(
        self,
        audio: bytes,
        fmt: AudioFormat,
        ctx: CallContext,
        *,
        duration_ms: int | None = None,
    ) -> Transcript:
        """转写一段音频（转码、切段由调用方完成）。静音时返回空文本，不算失败。

        Args:
            audio: 音频内容。
            fmt: 音频格式，必须在 ``input_spec.formats`` 里。
            ctx: 调用上下文（记账用）。
            duration_ms: 调用方已知的音频时长（ffprobe 读出）。用来检查单次时长上限；服务商不返回
                时长时（``openai-chat-audio``）也用它填结果的 ``duration_ms`` 和 ``llm_calls.audio_ms``。

        Raises:
            AudioInputError: 空音频、超过大小或时长上限。
            AudioFormatError: 格式不支持（包括服务端判定的格式错误）。
            LLMError: 其它失败。
        """
        provider, model = self._config.provider, self._config.model
        check_audio_input(
            audio, fmt, self._spec.asr, provider=provider, model=model, duration_ms=duration_ms
        )
        async with self._semaphore:
            started_at = self._ledger.clock.now()
            t0 = time.monotonic()
            common: dict[str, Any] = {
                "kind": "asr",
                "role": "asr",
                "provider": provider,
                "model": model,
                "ctx": ctx,
                "started_at": started_at,
            }
            try:
                transcript = await self._provider.transcribe(audio, fmt, self._config)
            except asyncio.CancelledError:
                self._ledger.record_later(
                    self._ledger.call(**common, latency_ms=_ms_since(t0), cancelled=True)
                )
                raise
            except Exception as err:
                self._ledger.on_error("asr", err)
                await self._ledger.record(
                    self._ledger.call(**common, latency_ms=_ms_since(t0), error=err)
                )
                raise
        if transcript.duration_ms <= 0 and duration_ms:
            transcript = replace(transcript, duration_ms=duration_ms)
        await self._ledger.record(
            self._ledger.call(
                **common,
                latency_ms=_ms_since(t0),
                usage=transcript.usage,
                audio_ms=transcript.duration_ms or None,
                provider_request_id=transcript.provider_log_id,
            )
        )
        self._ledger.on_success("asr")
        return transcript


class ModelRouter:
    """按角色取模型。在组合根里创建一次，进程退出时调用 ``aclose()``。

    Args:
        config: 校验过的模型配置。
        recorder: ``llm_calls`` 的记录器。
        health: 角色健康状态；None 时新建。
        clock: 时钟（``now()`` 返回带时区的时间）；None 时用系统时间。
        factory: 适配器工厂；None 时用 ``DefaultProviderFactory``。
        warnings: 加载配置时的告警（``check-models`` 显示）。
        config_path: 配置文件路径（``check-models`` 显示）。
    """

    def __init__(
        self,
        config: ModelsConfig,
        recorder: UsageRecorder,
        health: ModelHealth | None = None,
        *,
        clock: Clock | None = None,
        factory: ProviderFactory | None = None,
        warnings: Sequence[str] = (),
        config_path: str | None = None,
    ) -> None:
        self.config = config
        self.usage_recorder = recorder
        self.warnings = list(warnings)
        self.config_path = config_path
        clock = clock or SystemClock()
        roles = config.roles
        self.health = health or ModelHealth(
            {
                "agent": (roles.agent.provider, roles.agent.model),
                "fast": (roles.fast.provider, roles.fast.model),
                "vision": (roles.vision.provider, roles.vision.model),
                "reflect": (roles.reflect.provider, roles.reflect.model),
                "embedding": (roles.embedding.provider, roles.embedding.model),
                "asr": (roles.asr.provider, roles.asr.model),
            },
            now=clock.now,
        )
        self.prices = PriceBook(config)
        self._ledger = _Ledger(recorder, self.health, self.prices, clock)
        factory = factory or DefaultProviderFactory(now=clock.now)
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._chat_providers: dict[str, ChatProvider] = {}
        closers: list[Callable[[], Coroutine[Any, Any, None]]] = []

        def semaphore(name: str) -> asyncio.Semaphore:
            if name not in self._semaphores:
                self._semaphores[name] = asyncio.Semaphore(config.providers[name].max_concurrency)
            return self._semaphores[name]

        self._chat: dict[ChatRoleName, ChatModel] = {}
        for role_name in CHAT_ROLES:
            role: ChatRoleConfig = getattr(roles, role_name)
            if role.provider not in self._chat_providers:
                provider = factory.chat(role.provider, config.providers[role.provider])
                self._chat_providers[role.provider] = provider
                closers.append(provider.aclose)
            self._chat[role_name] = ChatModel(
                role_name,
                role,
                config.model_spec(role.provider, role.model),
                self._chat_providers[role.provider],
                semaphore(role.provider),
                self._ledger,
            )
        emb = roles.embedding
        self._embedding_provider = factory.embedding(emb.provider, config.providers[emb.provider])
        closers.append(self._embedding_provider.aclose)
        self._embedding = EmbeddingModel(
            emb,
            config.model_spec(emb.provider, emb.model),
            self._embedding_provider,
            semaphore(emb.provider),
            self._ledger,
        )
        asr = roles.asr
        self._asr_provider = factory.asr(asr.provider, config.providers[asr.provider])
        closers.append(self._asr_provider.aclose)
        self._asr = TranscriptionModel(
            asr,
            config.model_spec(asr.provider, asr.model),
            self._asr_provider,
            semaphore(asr.provider),
            self._ledger,
        )
        self._closers = closers
        self._closed = False

    def chat(self, role: ChatRoleName) -> ChatModel:
        """对话类角色：``agent``、``fast``、``vision``、``reflect``。"""
        return self._chat[role]

    def embedding(self) -> EmbeddingModel:
        """嵌入角色。"""
        return self._embedding

    def asr(self) -> TranscriptionModel:
        """语音转写角色。"""
        return self._asr

    # ---- 测试与诊断用：取底层适配器（例如给 fake provider 注入脚本） ----

    def chat_provider(self, role: ChatRoleName) -> ChatProvider:
        """对话角色背后的适配器（同一个 provider 的几个角色共用一个实例）。"""
        return self._chat_providers[self._chat[role].info.provider]

    def embedding_provider(self) -> EmbeddingProvider:
        """嵌入角色背后的适配器。"""
        return self._embedding_provider

    def asr_provider(self) -> TranscriptionProvider:
        """语音角色背后的适配器。"""
        return self._asr_provider

    async def aclose(self) -> None:
        """等后台记账写完，关闭全部 HTTP 连接（可以重复调用）。"""
        if self._closed:
            return
        self._closed = True
        await self._ledger.drain()
        for close in self._closers:
            try:
                await close()
            except Exception:
                logger.warning("关闭模型连接出错", exc_info=True)


def load_model_router(
    path: Path,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    clock: Clock | None = None,
    environ: dict[str, str] | None = None,
) -> ModelRouter:
    """读取 ``models.yaml``、做静态校验、创建 ``ModelRouter``（用量写进 ``llm_calls``）。

    只组装对象，不联网、不连数据库；告警写日志。

    Raises:
        ModelsConfigError: 配置不正确（进程应当启动失败）。
    """
    loaded = load_models_config(path, environ)
    for warning in loaded.warnings:
        logger.warning("模型配置：%s", warning)
    return ModelRouter(
        loaded.config,
        SqlUsageRecorder(session_factory),
        clock=clock,
        warnings=loaded.warnings,
        config_path=str(path),
    )
