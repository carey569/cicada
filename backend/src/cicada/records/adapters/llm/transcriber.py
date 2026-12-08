"""``Transcriber`` 的实现：``asr`` 角色（输入已由 ffmpeg 转码、必要时切段）。

对输入的要求（格式按优先顺序、切段长度）取自 ASR 模型的配置（``models.yaml`` 的 ``asr`` 声明）。
"""

import asyncio

from cicada.platform.llm import CallContext, LLMError, ModelRouter
from cicada.records.app.ports import (
    AudioFormat,
    AudioRequirements,
    Transcript,
    TranscriptSegment,
)

from .errors import translate_llm_error

DEFAULT_CONCURRENCY = 2


class RouterTranscriber:
    """最多同时转写 ``concurrency`` 路（给语音服务的并发上限留余量）。"""

    def __init__(self, router: ModelRouter, *, concurrency: int = DEFAULT_CONCURRENCY) -> None:
        self._router = router
        self._limit = asyncio.Semaphore(concurrency)

    @property
    def requirements(self) -> AudioRequirements:
        """ASR 模型声明的格式（按优先顺序）和切段长度。"""
        spec = self._router.asr().input_spec
        return AudioRequirements(formats=spec.formats, segment_seconds=spec.segment_seconds)

    async def transcribe(
        self,
        audio: bytes,
        fmt: AudioFormat,
        *,
        record_id: int,
        duration_ms: int | None = None,
    ) -> Transcript:
        """转写一段音频。

        Raises:
            TransientProcessingError: 服务暂时不可用（含繁忙、限流）。
            PermanentProcessingError: 格式不对、音频过大或过长。
        """
        context = CallContext(
            purpose="records.transcribe", subject_type="record", subject_id=str(record_id)
        )
        try:
            async with self._limit:
                result = await self._router.asr().transcribe(
                    audio, fmt, context, duration_ms=duration_ms
                )
        except LLMError as err:
            raise translate_llm_error(err) from err
        return Transcript(
            text=result.text,
            duration_ms=result.duration_ms,
            utterances=tuple(
                TranscriptSegment(u.start_ms, u.end_ms, u.text) for u in result.utterances
            ),
            log_id=result.provider_log_id,
        )
