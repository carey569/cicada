"""records 的 UnitOfWork。"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.db import SqlAlchemyUnitOfWork
from cicada.platform.files import FileStorage

from .albums import SqlAlbumRepository
from .repository import SqlRecordRepository


class RecordsUnitOfWork(SqlAlchemyUnitOfWork):
    """挂上记录和相册仓储；``uow.events``、``uow.jobs`` 与记录同一事务（平台提供）。"""

    records: SqlRecordRepository
    albums: SqlAlbumRepository

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], files: FileStorage
    ) -> None:
        super().__init__(session_factory)
        self._files = files

    def _bind_repositories(self, session: AsyncSession) -> None:
        self.records = SqlRecordRepository(session, self._files)
        self.albums = SqlAlbumRepository(session)
