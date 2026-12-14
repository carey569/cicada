"""用例：上传语音 / 图片 / 文件，生成一条记录（``POST /records/files``）。"""

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..domain.errors import IdempotencyConflictError, InvalidRecordError
from ..domain.model import FileInfo, Record, RecordKind, RecordOrigin
from .capture_text import add_record_and_enqueue, effective_captured_at
from .config import RecordsConfig
from .errors import DuplicateIdempotencyKeyError
from .ports import Clock, FileStore, ReminderLookup, UnitOfWorkFactory
from .views import CaptureResult, to_record_view, to_record_views

logger = logging.getLogger(__name__)

MAX_CAPTION_CHARS = 2000


@dataclass(frozen=True)
class UploadFileCommand:
    """上传文件。

    Attributes:
        stream: 文件内容（字节流）。
        filename: 客户端给的文件名（只用于展示和区分 TXT / MD，不信任它的扩展名）。
        caption: 附言。
        captured_at: 用户记下的时间。
        idempotency_key: 幂等键。
        taken_at: 照片的拍摄时间（前端从 EXIF 读出）；比现在晚超过容差的忽略。
    """

    stream: AsyncIterator[bytes]
    filename: str | None
    caption: str = ""
    captured_at: datetime | None = None
    idempotency_key: str | None = None
    origin: RecordOrigin = RecordOrigin.CAPTURE
    taken_at: datetime | None = None


def effective_taken_at(
    taken_at: datetime | None, now: datetime, tolerance: timedelta
) -> datetime | None:
    """拍摄时间：比现在晚超过容差（相机或手机时钟不对）的不用。

    Raises:
        InvalidRecordError: 没带时区。
    """
    if taken_at is None:
        return None
    if taken_at.utcoffset() is None:
        raise InvalidRecordError("takenAt 必须带时区")
    return taken_at if taken_at <= now + tolerance else None


class UploadFile:
    """存文件（事务外，按 sha256 去重）→ 重复提交检测 → 事务内写记录、挂接文件、入队、写事件。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        files: FileStore,
        clock: Clock,
        reminders: ReminderLookup,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._files = files
        self._clock = clock
        self._reminders = reminders
        self._config = config

    async def _replay(self, key: str) -> CaptureResult | None:
        async with self._uow() as uow:
            existing = await uow.records.find_by_idempotency_key(key)
        if existing is None:
            return None
        if existing.kind in (RecordKind.TEXT, RecordKind.LINK):
            raise IdempotencyConflictError
        [view] = await to_record_views(self._reminders, [existing])
        return CaptureResult(view, replayed=True)

    async def __call__(self, cmd: UploadFileCommand) -> CaptureResult:
        """执行。

        Raises:
            FileTooLargeError: 超过 50 MB。
            UnsupportedMediaTypeError: 类型不在白名单。
            IdempotencyConflictError: 幂等键已用于文字记录。
            InvalidRecordError: 时间没带时区、附言太长。
        """
        if cmd.idempotency_key is not None:
            replay = await self._replay(cmd.idempotency_key)
            if replay is not None:
                return replay
        caption = cmd.caption.strip()
        if len(caption) > MAX_CAPTION_CHARS:
            raise InvalidRecordError(f"附言不能超过 {MAX_CAPTION_CHARS} 字")
        now = self._clock.now()
        captured_at = effective_captured_at(
            cmd.captured_at, now, self._config.future_capture_tolerance
        )
        taken_at = effective_taken_at(cmd.taken_at, now, self._config.future_capture_tolerance)
        stored = await self._files.save_upload(
            cmd.stream, filename=cmd.filename, max_bytes=self._config.max_file_bytes
        )
        try:
            async with self._uow() as uow:
                latest = await uow.records.find_latest_by_file(stored.file_id)
                if (
                    latest is not None
                    and latest.created_at is not None
                    and now - latest.created_at <= self._config.duplicate_upload_window
                ):
                    # 连点两次上传：直接返回已有记录
                    [view] = await to_record_views(self._reminders, [latest])
                    return CaptureResult(view, replayed=True)
                record = Record.capture_file(
                    stored.file_id,
                    FileInfo(name=stored.name, mime=stored.mime, size=stored.size),
                    caption=caption,
                    captured_at=captured_at,
                    origin=cmd.origin,
                    idempotency_key=cmd.idempotency_key,
                    duplicate_of=latest.id if latest is not None else None,
                    taken_at=taken_at,
                )
                await uow.records.attach_file(stored.file_id)
                added = await add_record_and_enqueue(uow, record, now=now, config=self._config)
                await uow.commit()
        except DuplicateIdempotencyKeyError:
            assert cmd.idempotency_key is not None  # noqa: S101  只有带键时才会冲突
            replay = await self._replay(cmd.idempotency_key)
            if replay is None:  # pragma: no cover
                raise
            return replay
        logger.info("上传文件生成记录 %s（%s，%s）", added.id, added.kind.value, stored.mime)
        return CaptureResult(to_record_view(added))
