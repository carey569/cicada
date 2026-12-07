"""``AudioTranscoder`` 的实现：ffmpeg 子进程转成 16 kHz 单声道 Ogg Opus，ffprobe 读输出的时长。

只检查输出文件的时长：Chrome 的 MediaRecorder 生成的 webm 头里没有时长，ffprobe 对输入会返回 ``N/A``。
临时文件写在 ``<data_dir>/tmp``，用完删除；子进程用参数列表启动，不经过 shell。
"""

import asyncio
import contextlib
import logging
import uuid
from pathlib import Path

from cicada.records.app.errors import PermanentProcessingError, TransientProcessingError
from cicada.records.app.ports import TranscodedAudio

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 120.0
_STDERR_LIMIT = 500


class FfmpegTranscoder:
    """用 ffmpeg / ffprobe 转码和读时长。"""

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

    async def to_ogg_opus(self, src: Path, *, max_seconds: int) -> TranscodedAudio:
        """转码。

        Raises:
            PermanentProcessingError: ffmpeg 返回非零（``UNSUPPORTED_MEDIA_TYPE``）。
            TransientProcessingError: 超时、找不到 ffmpeg。
        """
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        output = self._tmp_dir / f"{uuid.uuid4().hex}.ogg"
        try:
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
                "-c:a",
                "libopus",
                "-b:a",
                "24k",
                "-application",
                "voip",
                "-t",
                str(max_seconds),
                "-f",
                "ogg",
                str(output),
            )
            if code != 0 or not output.exists() or output.stat().st_size == 0:
                logger.info(
                    "ffmpeg 转码失败（%s）：%s",
                    code,
                    stderr.decode(errors="replace")[:_STDERR_LIMIT],
                )
                raise PermanentProcessingError("UNSUPPORTED_MEDIA_TYPE", "录音文件无法解码")
            duration = await self.duration(output)
            data = await asyncio.to_thread(output.read_bytes)
            return TranscodedAudio(data=data, duration_seconds=duration)
        finally:
            output.unlink(missing_ok=True)
