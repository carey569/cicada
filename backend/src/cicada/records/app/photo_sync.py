"""用例：iPhone 相册同步（``/photo-sync/*``，iOS 相册同步设计 §3.2）。

手机上的 App 用设备令牌调用（鉴权由 identity 的中间件负责，这里不管）：

- ``LookupSyncedPhotos``：哪些照片服务器上已经有了（App 重装后避免重复导出、上传）。
- ``SyncPhoto``：上传一张原图，生成一条 ``origin=photo_sync`` 的图片记录。

记下时间取拍摄时间（没有时取上传时间），补传的几千张历史照片才能按拍摄先后排列、按时间检索。
加工任务的优先级低于手动记录；历史照片的加工排到模型的非高峰时段。
"""

import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime

from ..domain.errors import UnsupportedMediaTypeError
from ..domain.model import FileInfo, Record, RecordId, RecordKind, RecordOrigin, kind_for_mime
from ..domain.photo_sync import (
    SyncStatus,
    check_lookup_keys,
    idempotency_key_for,
    key_of,
    status_of_existing,
)
from .capture_text import add_record_and_enqueue
from .config import RecordsConfig
from .errors import DuplicateIdempotencyKeyError
from .ports import Clock, FileStore, OffPeakPlanner, UnitOfWorkFactory
from .upload_file import effective_taken_at

logger = logging.getLogger(__name__)

NEW_PHOTO_PRIORITY = -10
"""新拍的照片：排在手动记录（0）之后。"""
BACKFILL_PRIORITY = -20
"""补传的历史照片：最后做，并且避开高峰。"""


@dataclass(frozen=True)
class SyncPhotoCommand:
    """上传一张照片。

    Attributes:
        key: 照片 key（32 位小写十六进制）。
        stream: 原图字节流。
        filename: 原文件名（只用于展示）。
        taken_at: 拍摄时间（手机上的创建时间）。
        backfill: 是否是补传的历史照片。
    """

    key: str
    stream: AsyncIterator[bytes]
    filename: str | None = None
    taken_at: datetime | None = None
    backfill: bool = False


@dataclass(frozen=True)
class SyncPhotoResult:
    """同步结果；``record_id`` 在跳过且找不到记录时为 None。"""

    status: SyncStatus
    record_id: RecordId | None


class LookupSyncedPhotos:
    """查询哪些照片服务器上已经有了（含在 Cicada 里删掉的）。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, keys: Sequence[str]) -> list[str]:
        """返回已知的 key（按传入顺序）。

        Raises:
            InvalidRecordError: 超过 500 个，或格式不对。
        """
        wanted = check_lookup_keys(keys)
        async with self._uow() as uow:
            known = await uow.records.known_idempotency_keys(
                [idempotency_key_for(k) for k in wanted]
            )
        found = {key_of(k) for k in known}
        return [k for k in wanted if k in found]


class SyncPhoto:
    """同一 key 已有记录 → 直接返回；否则存文件 → 同样内容已有记录 → 返回；否则建记录、入队加工。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        files: FileStore,
        clock: Clock,
        off_peak: OffPeakPlanner,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._files = files
        self._clock = clock
        self._off_peak = off_peak
        self._config = config

    async def _existing(self, idempotency_key: str) -> SyncPhotoResult | None:
        async with self._uow() as uow:
            existing = await uow.records.find_by_idempotency_key(idempotency_key)
        if existing is None:
            return None
        return SyncPhotoResult(status_of_existing(existing), existing.id)

    async def __call__(self, cmd: SyncPhotoCommand) -> SyncPhotoResult:
        """执行。

        Raises:
            InvalidRecordError: key 格式不对、拍摄时间没带时区。
            FileTooLargeError: 超过 50 MB 或 5000 万像素。
            UnsupportedMediaTypeError: 不是支持的图片类型。
        """
        idempotency_key = idempotency_key_for(cmd.key)
        found = await self._existing(idempotency_key)
        if found is not None:
            return found
        now = self._clock.now()
        taken_at = effective_taken_at(cmd.taken_at, now, self._config.future_capture_tolerance)
        stored = await self._files.save_upload(
            cmd.stream, filename=cmd.filename, max_bytes=self._config.max_file_bytes
        )
        if kind_for_mime(stored.mime) is not RecordKind.IMAGE:
            raise UnsupportedMediaTypeError(stored.mime)
        try:
            async with self._uow() as uow:
                same_file = await uow.records.find_latest_by_file(stored.file_id)
                if same_file is not None:
                    return SyncPhotoResult(SyncStatus.EXISTS, same_file.id)
                deleted = await uow.records.find_deleted_by_file(stored.file_id)
                if deleted is not None:
                    return SyncPhotoResult(SyncStatus.SKIPPED, deleted.id)
                record = Record.capture_file(
                    stored.file_id,
                    FileInfo(name=stored.name, mime=stored.mime, size=stored.size),
                    caption="",
                    captured_at=taken_at or now,
                    origin=RecordOrigin.PHOTO_SYNC,
                    idempotency_key=idempotency_key,
                    taken_at=taken_at,
                )
                await uow.records.attach_file(stored.file_id)
                added = await add_record_and_enqueue(
                    uow,
                    record,
                    now=now,
                    config=self._config,
                    priority=BACKFILL_PRIORITY if cmd.backfill else NEW_PHOTO_PRIORITY,
                    run_after=self._off_peak.next_off_peak(now) if cmd.backfill else None,
                )
                await uow.commit()
        except DuplicateIdempotencyKeyError:
            # 同一张照片的两次上传同时到达：后到的那次返回先到的记录
            found = await self._existing(idempotency_key)
            if found is None:  # pragma: no cover
                raise
            return found
        logger.info("相册同步生成记录 %s（%s）", added.id, stored.mime)
        return SyncPhotoResult(SyncStatus.CREATED, added.id)
