"""``AudioTranscoder`` 的实现：ffmpeg 子进程转成 16 kHz 单声道音频（格式由 ASR 模型的配置决定），
ffprobe 读输出的时长；时长超过切段长度时用 ffmpeg 的 segment 封装器（``-c copy``，不再重新编码）切开，
交给转写服务逐段转写（切段长度来自 ASR 模型配置的 ``segment_seconds``）。

| 格式 | 编码 |
|---|---|
| ``mp3`` | libmp3lame 32 kbps（火山方舟 / 火山引擎；20 分钟约 4.8 MB） |
| ``ogg_opus`` | libopus 24 kbps、``-application voip``（火山引擎实时 / 极速版首选；20 分钟约 3.6 MB） |
| ``wav`` | 16 位 PCM（约 1.9 MB / 分钟，只在模型不支持前两种时用） |

只检查输出文件的时长：Chrome 的 MediaRecorder 生成的 webm 头里没有时长，ffprobe 对输入会返回 ``N/A``。
每次调用在 ``<data_dir>/tmp`` 下建一个临时目录，用完整个删除；子进程用参数列表启动，不经过 shell。
"""

import asyncio
import contextlib
import csv
import logging
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from cicada.records.app.errors import PermanentProcessingError, TransientProcessingError
from cicada.records.app.ports import AudioFormat, AudioSegment, TranscodedAudio

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 120.0
SEGMENT_TOLERANCE_SECONDS = 1.0
"""时长只比切段长度多出不到这么多时不切（免得切出一段几十毫秒的尾巴）。"""
_STDERR_LIMIT = 500


@dataclass(frozen=True)
class _Encoding:
    extension: str
    muxer: str
    codec_args: tuple[str, ...]


_ENCODINGS: dict[AudioFormat, _Encoding] = {
    "mp3": _Encoding("mp3", "mp3", ("-c:a", "libmp3lame", "-b:a", "32k")),
    "ogg_opus": _Encoding("ogg", "ogg", ("-c:a", "libopus", "-b:a", "24k", "-application", "voip")),
    "wav": _Encoding("wav", "wav", ("-c:a", "pcm_s16le")),
}
SUPPORTED_FORMATS: tuple[AudioFormat, ...] = ("mp3", "ogg_opus", "wav")


def _ms(seconds: float | None) -> int | None:
    return None if seconds is None else round(seconds * 1000)


class FfmpegTranscoder:
    """用 ffmpeg / ffprobe 转码、切段和读时长。"""

    def __init__(
        self,
        tmp_dir: Path,
        *,
        ffmpeg: str = "ffmpeg",
        ffprobe: str = "ffprobe",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._tmp_dir = tmp_dir
        self._ffmpeg = ffmpeg
        self._ffprobe = ffprobe
        self._timeout = timeout_seconds

    @property
    def formats(self) -> tuple[AudioFormat, ...]:
        """能产出的格式。"""
        return SUPPORTED_FORMATS

    async def _run(self, *args: str) -> tuple[int, bytes, bytes]:
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as err:
            raise TransientProcessingError(f"找不到 {args[0]}") from err
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), self._timeout)
        except TimeoutError as err:
            process.kill()
            with contextlib.suppress(ProcessLookupError):
                await process.wait()
            raise TransientProcessingError(
                f"{Path(args[0]).name} 超过 {self._timeout:g} 秒"
            ) from err
        return process.returncode or 0, stdout, stderr

    async def duration(self, path: Path) -> float | None:
        """读文件时长（秒）；读不到（``N/A``）时返回 None。"""
        code, stdout, _ = await self._run(
            self._ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        )
        if code != 0:
            return None
        try:
            return float(stdout.decode().strip())
        except ValueError:
            return None

    def _failed(self, what: str, code: int, stderr: bytes) -> PermanentProcessingError:
        logger.info(
            "ffmpeg %s失败（%s）：%s", what, code, stderr.decode(errors="replace")[:_STDERR_LIMIT]
        )
        return PermanentProcessingError("UNSUPPORTED_MEDIA_TYPE", f"录音文件无法{what}")

    async def transcode(
        self,
        src: Path,
        *,
        fmt: AudioFormat,
        max_seconds: int,
        segment_seconds: int | None = None,
    ) -> TranscodedAudio:
        """转码，必要时切段。

        Raises:
            PermanentProcessingError: ffmpeg 返回非零（``UNSUPPORTED_MEDIA_TYPE``）。
            TransientProcessingError: 超时、找不到 ffmpeg。
        """
        encoding = _ENCODINGS[fmt]
        work = self._tmp_dir / uuid.uuid4().hex
        work.mkdir(parents=True, exist_ok=True)
        try:
            output = work / f"audio.{encoding.extension}"
            code, _, stderr = await self._run(
                self._ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(src),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                *encoding.codec_args,
                "-t",
                str(max_seconds),
                "-f",
                encoding.muxer,
                str(output),
            )
            if code != 0 or not output.exists() or output.stat().st_size == 0:
                raise self._failed("解码", code, stderr)
            duration = await self.duration(output)
            if (
                segment_seconds is None
                or duration is None
                or duration <= segment_seconds + SEGMENT_TOLERANCE_SECONDS
            ):
                data = await asyncio.to_thread(output.read_bytes)
                segment = AudioSegment(data=data, start_ms=0, duration_ms=_ms(duration))
                return TranscodedAudio(format=fmt, segments=(segment,), duration_seconds=duration)
            segments = await self._split(output, work, encoding, segment_seconds)
            return TranscodedAudio(format=fmt, segments=segments, duration_seconds=duration)
        finally:
            await asyncio.to_thread(shutil.rmtree, work, ignore_errors=True)

    async def _split(
        self, source: Path, work: Path, encoding: _Encoding, segment_seconds: int
    ) -> tuple[AudioSegment, ...]:
        """按 ``segment_seconds`` 切开（在帧边界上切，不重新编码）。

        每段的起止时间取自 segment 封装器写的清单（CSV：文件名,起点秒,终点秒）；ffprobe 对切开的 mp3
        段估出的时长不准。
        """
        listing = work / "segments.csv"
        code, _, stderr = await self._run(
            self._ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-c",
            "copy",
            "-f",
            "segment",
            "-segment_time",
            str(segment_seconds),
            "-segment_format",
            encoding.muxer,
            "-segment_list",
            str(listing),
            "-segment_list_type",
            "csv",
            "-reset_timestamps",
            "1",
            str(work / f"part_%03d.{encoding.extension}"),
        )
        if code != 0 or not listing.exists():
            raise self._failed("切段", code, stderr)
        rows = list(csv.reader((await asyncio.to_thread(listing.read_text)).splitlines()))
        segments: list[AudioSegment] = []
        try:
            for name, start, end in rows:
                data = await asyncio.to_thread((work / Path(name).name).read_bytes)
                start_ms = round(float(start) * 1000)
                segments.append(
                    AudioSegment(
                        data=data,
                        start_ms=start_ms,
                        duration_ms=round(float(end) * 1000) - start_ms,
                    )
                )
        except (ValueError, OSError) as err:
            raise self._failed("切段", code, f"切段清单不对：{err}".encode()) from err
        if not segments:
            raise self._failed("切段", code, b"segment list is empty")
        return tuple(segments)
