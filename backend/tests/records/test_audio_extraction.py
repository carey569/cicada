"""语音正文提取的编排：按 ASR 模型声明的格式转码、长音频切段逐段转写、结果拼接（真实 ffmpeg）。"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from cicada.records.adapters.media.ffmpeg import FfmpegTranscoder
from cicada.records.app.config import RecordsConfig
from cicada.records.app.errors import PermanentProcessingError
from cicada.records.app.extraction import (
    ContentExtractor,
    choose_audio_format,
    merge_transcripts,
)
from cicada.records.app.ports import (
    AudioFormat,
    AudioRequirements,
    AudioSegment,
    Transcript,
    TranscriptSegment,
)
from cicada.records.domain.model import ContentSource, FileInfo, Record, RecordWarning
from tests.records.support import make_audio


class _LocalFiles:
    """只实现 ``local_path``：语音提取只用到它。"""

    def __init__(self, path: Path) -> None:
        self._path = path

    async def local_path(self, file_id: int) -> Path:
        return self._path


class _ScriptedTranscriber:
    """按顺序返回预设的转写结果，记下每次调用的格式、字节数和时长。"""

    def __init__(self, requirements: AudioRequirements, results: list[Transcript]) -> None:
        self._requirements = requirements
        self._results = list(results)
        self.calls: list[tuple[AudioFormat, int, int | None]] = []

    @property
    def requirements(self) -> AudioRequirements:
        return self._requirements

    async def transcribe(
        self,
        audio: bytes,
        fmt: AudioFormat,
        *,
        record_id: int,
        duration_ms: int | None = None,
    ) -> Transcript:
        self.calls.append((fmt, len(audio), duration_ms))
        return self._results.pop(0)


def audio_record(path: Path) -> Record:
    record = Record.capture_file(
        1,
        FileInfo(path.name, "audio/wav", path.stat().st_size),
        caption="",
        captured_at=datetime.now(UTC),
    )
    record.id = 7
    return record


def extractor(path: Path, transcriber: _ScriptedTranscriber, tmp: Path) -> ContentExtractor:
    return ContentExtractor(
        files=_LocalFiles(path),  # type: ignore[arg-type]  # 只用到 local_path
        transcoder=FfmpegTranscoder(tmp),
        transcriber=transcriber,
        fetcher=None,  # type: ignore[arg-type]
        images=None,  # type: ignore[arg-type]
        documents=None,  # type: ignore[arg-type]
        config=RecordsConfig(),
    )


@pytest.mark.parametrize(
    ("formats", "expected"),
    [(("mp3", "wav"), "mp3"), (("wav", "mp3"), "wav"), (("ogg_opus", "wav", "mp3"), "ogg_opus")],
)
async def test_transcodes_to_first_format_the_model_declares(
    tmp_path: Path, formats: tuple[AudioFormat, ...], expected: AudioFormat
) -> None:
    source = tmp_path / "voice.wav"
    await make_audio(source, seconds=1.0, fmt="wav")
    transcriber = _ScriptedTranscriber(
        AudioRequirements(formats=formats), [Transcript(text="你好", duration_ms=0)]
    )
    extraction = await extractor(source, transcriber, tmp_path / "tmp").extract(
        audio_record(source), final_attempt=False
    )
    [(fmt, size, duration_ms)] = transcriber.calls
    assert fmt == expected
    assert size > 0
    assert duration_ms is not None
    assert 900 < duration_ms < 1200
    assert extraction.content == "你好"
    assert extraction.content_source is ContentSource.ASR
    asr = extraction.meta_patch["asr"]
    assert isinstance(asr, dict)
    assert asr["durationMs"] == duration_ms  # 转写服务不给时长时用 ffprobe 读出的
    assert asr["utterances"] == [{"startMs": 0, "endMs": duration_ms, "text": "你好"}]


async def test_long_audio_is_transcribed_segment_by_segment(tmp_path: Path) -> None:
    source = tmp_path / "long.wav"
    await make_audio(source, seconds=5, fmt="wav")
    transcriber = _ScriptedTranscriber(
        AudioRequirements(formats=("mp3", "wav"), segment_seconds=2),
        [
            Transcript(text="第一段。", duration_ms=0, log_id="a"),
            Transcript(text="", duration_ms=0, log_id="b"),  # 中间一段没人说话
            Transcript(text=" 第三段。", duration_ms=0, log_id="c"),
        ],
    )
    extraction = await extractor(source, transcriber, tmp_path / "tmp").extract(
        audio_record(source), final_attempt=False
    )
    assert [fmt for fmt, _, _ in transcriber.calls] == ["mp3", "mp3", "mp3"]
    durations = [d for _, _, d in transcriber.calls]
    assert all(d is not None and d <= 2200 for d in durations)
    assert extraction.content == "第一段。\n第三段。"
    asr = extraction.meta_patch["asr"]
    assert isinstance(asr, dict)
    first, third = asr["utterances"]
    assert (first["startMs"], first["text"]) == (0, "第一段。")
    assert third["startMs"] > 3900  # 第三段从 4 秒左右开始
    assert third["text"] == "第三段。"
    assert abs(asr["durationMs"] - 5000) < 200
    assert asr["logId"] == "a,b,c"
    assert extraction.warnings == []


async def test_all_segments_silent_is_silent_audio(tmp_path: Path) -> None:
    source = tmp_path / "quiet.wav"
    await make_audio(source, seconds=3, fmt="wav", silent=True)
    transcriber = _ScriptedTranscriber(
        AudioRequirements(formats=("mp3",), segment_seconds=1),
        [Transcript(text="", duration_ms=0) for _ in range(4)],
    )
    extraction = await extractor(source, transcriber, tmp_path / "tmp").extract(
        audio_record(source), final_attempt=False
    )
    assert len(transcriber.calls) >= 2
    assert extraction.content == ""
    assert extraction.warnings == [RecordWarning.SILENT_AUDIO]


def test_choose_audio_format_without_common_format() -> None:
    with pytest.raises(PermanentProcessingError) as caught:
        choose_audio_format(("wav",), ("mp3", "ogg_opus"))
    assert caught.value.code == "UNSUPPORTED_MEDIA_TYPE"


def test_merge_offsets_provider_utterances() -> None:
    merged = merge_transcripts(
        [
            (
                AudioSegment(b"", 0, 300_000),
                Transcript(
                    "第一句。第二句。",
                    300_000,
                    (
                        TranscriptSegment(0, 1000, "第一句。"),
                        TranscriptSegment(1000, 2500, "第二句。"),
                    ),
                ),
            ),
            (
                AudioSegment(b"", 300_000, 60_000),
                Transcript("第三句。", 59_500, (TranscriptSegment(200, 1800, "第三句。"),)),
            ),
        ]
    )
    assert merged.text == "第一句。第二句。\n第三句。"
    assert merged.utterances[-1] == TranscriptSegment(300_200, 301_800, "第三句。")
    assert merged.duration_ms == 359_500
    assert merged.log_id is None
