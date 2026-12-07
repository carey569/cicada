"""文件存储（本地卷）。

目录结构::

    <data_dir>/files/ab/cd/abcdef0123…   # sha256 前两段做两级目录，文件名就是完整 sha256
    <data_dir>/tmp/                       # 上传中、转码中的临时文件；与 files 同卷，rename 是原子的

上传流程：路由把请求体流式交给 ``save_stream``（新文件状态 ``pending``）→ 领域用例在自己的
事务里建业务数据并调用 ``attach`` → 失败时文件停在 ``pending``，由每日维护清理。
"""

import asyncio
import hashlib
import logging
import uuid
from collections.abc import AsyncIterable, Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import filetype
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)

OCTET_STREAM = "application/octet-stream"
_SNIFF_BYTES = 8192


class FileTooLargeError(Exception):
    """上传内容超过上限；由使用方（如 records）登记为 ``FILE_TOO_LARGE``（413）。"""

    def __init__(self, max_bytes: int) -> None:
        super().__init__(f"文件超过 {max_bytes / 1024 / 1024:g} MB 上限")
        self.max_bytes = max_bytes


class UnsupportedMediaTypeError(Exception):
    """按文件头识别出的类型不在允许清单里；由使用方登记为 ``UNSUPPORTED_MEDIA_TYPE``（415）。"""

    def __init__(self, mime: str) -> None:
        super().__init__(f"不支持的文件类型: {mime}")
        self.mime = mime


class StoredFileNotFoundError(LookupError):
    """文件记录不存在。"""


@dataclass(frozen=True)
class StoredFile:
    """一条文件记录。"""

    id: int
    sha256: str
    mime: str
    size: int
    original_name: str | None
    status: str = "pending"


def detect_mime(head: bytes) -> str:
    """按文件头（magic bytes）识别类型；识别不出来时为 ``application/octet-stream``。"""
    kind = filetype.guess(head)
    if kind is None:
        return OCTET_STREAM
    return str(kind.mime)


def storage_path_for(sha256: str) -> str:
    """文件相对 ``files/`` 的存储路径。"""
    return f"{sha256[:2]}/{sha256[2:4]}/{sha256}"


def _write_chunk(handle: BinaryIO, update_hash: Callable[[bytes], None], chunk: bytes) -> None:
    update_hash(chunk)
    handle.write(chunk)


def _place_file(tmp: Path, final: Path) -> None:
    final.parent.mkdir(parents=True, exist_ok=True)
    if final.exists():
        tmp.unlink(missing_ok=True)
    else:
        tmp.replace(final)


class FileStorage:
    """文件的保存、挂接、读取路径和删除。"""

    def __init__(self, data_dir: Path, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.files_dir = data_dir / "files"
        self.tmp_dir = data_dir / "tmp"
        self._session_factory = session_factory

    def ensure_dirs(self) -> None:
        """创建 files、tmp 目录（不存在时）。"""
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    def temp_path(self, suffix: str = "") -> Path:
        """一个新的临时文件路径（不创建文件），给转码等中间产物用；用完由调用方删除。"""
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        return self.tmp_dir / f"{uuid.uuid4().hex}{suffix}"

    def path_of(self, file: StoredFile) -> Path:
        """文件在磁盘上的绝对路径。"""
        return self.files_dir / storage_path_for(file.sha256)

    async def save_stream(
        self,
        chunks: AsyncIterable[bytes],
        *,
        original_name: str | None,
        max_bytes: int,
        allowed_mimes: Collection[str],
    ) -> StoredFile:
        """边收边写临时文件并计算 sha256，然后存入 ``files/``。

        内容已存在时复用已有记录。新文件状态为 ``pending``，需要引用它的领域在业务事务里 ``attach``。

        Raises:
            FileTooLargeError: 超过 ``max_bytes``，立即中止。
            UnsupportedMediaTypeError: 识别出的类型不在 ``allowed_mimes`` 里。
        """
        tmp = self.temp_path(".upload")
        try:
            hasher = hashlib.sha256()
            size = 0
            head = bytearray()
            with tmp.open("wb") as handle:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > max_bytes:
                        raise FileTooLargeError(max_bytes)
                    if len(head) < _SNIFF_BYTES:
                        head.extend(chunk[: _SNIFF_BYTES - len(head)])
                    await asyncio.to_thread(_write_chunk, handle, hasher.update, chunk)
            mime = detect_mime(bytes(head))
            if mime not in allowed_mimes:
                raise UnsupportedMediaTypeError(mime)
            digest = hasher.hexdigest()
            await asyncio.to_thread(_place_file, tmp, self.files_dir / storage_path_for(digest))
            return await self._insert_or_reuse(digest, mime, size, original_name)
        finally:
            tmp.unlink(missing_ok=True)

    async def save_bytes(
        self,
        data: bytes,
        *,
        original_name: str | None,
        max_bytes: int,
        allowed_mimes: Collection[str],
    ) -> StoredFile:
        """``save_stream`` 的便捷版本：内容已经在内存里时用。"""

        async def _one_chunk() -> AsyncIterable[bytes]:
            yield data

        return await self.save_stream(
            _one_chunk(),
            original_name=original_name,
            max_bytes=max_bytes,
            allowed_mimes=allowed_mimes,
        )

    async def _insert_or_reuse(
        self, digest: str, mime: str, size: int, original_name: str | None
    ) -> StoredFile:
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    text(
                        "INSERT INTO files (sha256, mime, size, storage_path, original_name) "
                        "VALUES (:sha256, :mime, :size, :path, :name) "
                        "ON CONFLICT (sha256) DO NOTHING RETURNING id"
                    ),
                    {
                        "sha256": digest,
                        "mime": mime,
                        "size": size,
                        "path": storage_path_for(digest),
                        "name": original_name,
                    },
                )
            ).one_or_none()
            if row is not None:
                return StoredFile(int(row.id), digest, mime, size, original_name, "pending")
            # 内容已存在：复用。未挂接的顺延过期时间，避免刚复用就被维护任务清理。
            existing = (
                await session.execute(
                    text(
                        "UPDATE files SET created_at = CASE WHEN status = 'pending' "
                        "THEN now() ELSE created_at END "
                        "WHERE sha256 = :sha256 "
                        "RETURNING id, sha256, mime, size, original_name, status"
                    ),
                    {"sha256": digest},
                )
            ).one()
            return _to_stored_file(existing)

    async def attach(self, session: AsyncSession, file_id: int) -> None:
        """在业务事务里把文件标成 ``attached``；由引用它的领域调用。

        Raises:
            StoredFileNotFoundError: 文件记录不存在。
        """
        result = await session.execute(
            text("UPDATE files SET status = 'attached' WHERE id = :id RETURNING id"),
            {"id": file_id},
        )
        if result.one_or_none() is None:
            raise StoredFileNotFoundError(f"文件 {file_id} 不存在")

    async def get(self, file_id: int) -> StoredFile | None:
        """按 ID 读取文件记录。"""
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT id, sha256, mime, size, original_name, status FROM files WHERE id = :id"
                    ),
                    {"id": file_id},
                )
            ).one_or_none()
        return None if row is None else _to_stored_file(row)

    async def delete(self, file_id: int) -> bool:
        """删除文件记录和磁盘上的文件；引用关系由调用方保证（例如没有未删除的记录再引用它）。"""
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    text("DELETE FROM files WHERE id = :id RETURNING sha256"), {"id": file_id}
                )
            ).one_or_none()
        if row is None:
            return False
        path = self.files_dir / storage_path_for(str(row.sha256))
        await asyncio.to_thread(path.unlink, missing_ok=True)
        return True


def _to_stored_file(row: Row[Any]) -> StoredFile:
    return StoredFile(
        id=int(row.id),
        sha256=str(row.sha256),
        mime=str(row.mime),
        size=int(row.size),
        original_name=row.original_name,
        status=str(row.status),
    )


def remove_empty_dirs(root: Path) -> None:
    """删除 ``root`` 下的空目录（不删除 root 本身）。"""
    for path, _dirnames, _filenames in root.walk(top_down=False):
        if path != root:
            try:
                path.rmdir()
            except OSError:
                continue
