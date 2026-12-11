"""用例：取图片记录的缩略图（``GET /records/{id}/thumbnail``，照片相册设计 §5）。"""

from pathlib import Path

from ..domain.errors import ThumbnailUnavailableError
from ..domain.model import RecordId, RecordKind
from .ports import ThumbnailMaker, UnitOfWorkFactory


class GetRecordThumbnail:
    """找到图片记录的原文件，返回长边 480 像素的缩略图（按文件缓存）。"""

    def __init__(self, uow: UnitOfWorkFactory, thumbnails: ThumbnailMaker) -> None:
        self._uow = uow
        self._thumbnails = thumbnails

    async def __call__(self, record_id: RecordId) -> Path:
        """执行。

        Raises:
            RecordNotFoundError: 记录不存在或已删除。
            ThumbnailUnavailableError: 不是图片记录，或原文件丢失、打不开。
        """
        async with self._uow() as uow:
            record = await uow.records.get(record_id)
        if record.kind is not RecordKind.IMAGE or record.file_id is None:
            raise ThumbnailUnavailableError(record_id)
        path = await self._thumbnails.thumbnail(record.file_id)
        if path is None:
            raise ThumbnailUnavailableError(record_id)
        return path
