"""``FileStore`` 的实现：包装平台的 ``FileStorage`` 和上传校验（``UploadGuard``）。

平台异常（``FileTooLargeError``、``UnsupportedMediaTypeError``、``StoredFileNotFoundError``）在这里转换成
records 的领域异常，app 层不接触 ``cicada.platform``。
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path

from cicada.platform.files import (
    FileStorage,
    StoredFile,
)
from cicada.platform.files import (
    FileTooLargeError as PlatformFileTooLargeError,
)
from cicada.platform.files import (
    UnsupportedMediaTypeError as PlatformUnsupportedMediaTypeError,
)
from cicada.platform.security.uploads import (
    GUARDED_STORAGE_MIMES,
    UploadGuard,
    inspect_saved_upload,
    sanitize_filename,
)
from cicada.records.app.ports import StoredUpload
from cicada.records.domain.errors import (
    FileTooLargeError,
    RecordFileMissingError,
    UnsupportedMediaTypeError,
)

logger = logging.getLogger(__name__)

FETCHED_MIMES = frozenset({"application/pdf"})


class StorageFileStore:
    """文件的保存、读取、路径和删除。"""

    def __init__(self, storage: FileStorage) -> None:
        self._storage = storage

    @property
    def storage(self) -> FileStorage:
        """平台的文件存储（转码时取临时目录用）。"""
        return self._storage

    async def save_upload(
        self, stream: AsyncIterator[bytes], *, filename: str | None, max_bytes: int
    ) -> StoredUpload:
        """边收边检查边写盘，再做需要完整文件的检查（DOCX 解压、图片像素、文本编码）。"""
        guard = UploadGuard(max_bytes=max_bytes, filename=filename)
        name = sanitize_filename(filename)
        try:
            stored = await self._storage.save_stream(
                guard.wrap(stream),
                original_name=name,
                max_bytes=max_bytes,
                allowed_mimes=GUARDED_STORAGE_MIMES,
            )
            upload_type = guard.result
            await inspect_saved_upload(self._storage.path_of(stored), upload_type)
        except PlatformFileTooLargeError as err:
            raise FileTooLargeError(err.max_bytes, str(err)) from err
        except PlatformUnsupportedMediaTypeError as err:
            raise UnsupportedMediaTypeError(err.mime) from err
        return StoredUpload(
            file_id=stored.id,
            sha256=stored.sha256,
            mime=upload_type.mime,
            size=stored.size,
            name=name,
        )

    async def save_fetched(self, data: bytes, *, filename: str | None, mime: str) -> StoredUpload:
        """保存抓取到的 PDF（按文件头再确认一次类型）。"""
        name = sanitize_filename(filename)
        try:
            stored = await self._storage.save_bytes(
                data, original_name=name, max_bytes=max(len(data), 1), allowed_mimes=FETCHED_MIMES
            )
        except PlatformUnsupportedMediaTypeError as err:
            raise UnsupportedMediaTypeError(err.mime) from err
        return StoredUpload(stored.id, stored.sha256, mime, stored.size, name)

    async def _stored(self, file_id: int) -> StoredFile:
        stored = await self._storage.get(file_id)
        if stored is None:
            raise RecordFileMissingError
        return stored

    async def local_path(self, file_id: int) -> Path:
        """磁盘路径；文件记录或磁盘文件不存在时抛 ``RecordFileMissingError``。"""
        path = self._storage.path_of(await self._stored(file_id))
        if not await asyncio.to_thread(path.is_file):
            logger.error("文件 %s 在磁盘上不存在", file_id)
            raise RecordFileMissingError
        return path

    async def read(self, file_id: int) -> bytes:
        """读出全部内容。"""
        path = await self.local_path(file_id)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except OSError as err:
            raise RecordFileMissingError from err

    async def sha256(self, file_id: int) -> str:
        """文件的 sha256。"""
        return (await self._stored(file_id)).sha256

    async def delete(self, file_id: int) -> bool:
        """删除文件记录和磁盘文件。"""
        return await self._storage.delete(file_id)
