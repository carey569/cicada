"""``Transcriber`` 的实现：``asr`` 角色（输入已由 ffmpeg 转成 Ogg Opus）。"""

import asyncio

from cicada.platform.llm import CallContext, LLMError, ModelRouter
from cicada.records.app.ports import Transcript, TranscriptSegment

from .errors import translate_llm_error

DEFAULT_CONCURRENCY = 2


class RouterTranscriber:
    """最多同时转写 ``concurrency`` 路（火山引擎极速版默认 5 路并发，给别的调用留余量）。"""

    def __init__(self, router: ModelRouter, *, concurrency: int = DEFAULT_CONCURRENCY) -> None:
        self._router = router
        self._limit = asyncio.Semaphore(concurrency)

    async def transcribe(self, audio: bytes, mime: str, *, record_id: int) -> Transcript:
        """转写。

        Raises:
            TransientProcessingError: 服务暂时不可用（含火山引擎繁忙）。
            PermanentProcessingError: 格式不对、音频过大。
        """
        context = CallContext(
            purpose="records.transcribe", subject_type="record", subject_id=str(record_id)
        )
        try:
            async with self._limit:
                result = await self._router.asr().transcribe(audio, "ogg_opus", context)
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
