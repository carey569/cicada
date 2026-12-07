"""用例：取记录的原文件（``GET /records/{id}/file``）。

文件类记录返回上传的文件；链接指向 PDF 时返回抓取时存下的文件（``meta.web.fileId``）。
"""

from dataclasses import dataclass
from pathlib import Path

from ..domain.errors import RecordFileMissingError
from ..domain.model import RecordId
from .ports import FileStore, UnitOfWorkFactory
from .views import to_record_view


@dataclass(frozen=True)
class RecordFile:
    """要下载的文件：磁盘路径、真实类型、给人看的文件名。"""

    path: Path
    mime: str
    name: str | None


class GetRecordFile:
    """找到记录引用的文件。"""

    def __init__(self, uow: UnitOfWorkFactory, files: FileStore) -> None:
        self._uow = uow
        self._files = files

    async def __call__(self, record_id: RecordId) -> RecordFile:
        """执行。

        Raises:
            RecordNotFoundError: 记录不存在或已删除。
            RecordFileMissingError: 记录没有原文件，或文件在存储里找不到。
        """
        async with self._uow() as uow:
            record = await uow.records.get(record_id)
        file_id = record.file_id
        if file_id is None:
            web = record.meta.get("web")
            web_file = web.get("fileId") if isinstance(web, dict) else None
            file_id = web_file if isinstance(web_file, int) else None
        view = to_record_view(record)
        if file_id is None or view.file is None:
            raise RecordFileMissingError(record_id)
        try:
            path = await self._files.local_path(file_id)
        except RecordFileMissingError as err:
            raise RecordFileMissingError(record_id) from err
        return RecordFile(path=path, mime=view.file.mime, name=view.file.name)
