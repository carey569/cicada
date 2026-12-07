"""用例：清理删除超过 30 天的记录和它们的原文件（每日维护的一步，共用约定第 11 节第 4 条）。

删除记录后原文件保留 30 天，期间可以恢复；过期后物理删除记录（分块级联），
再删除不再被任何记录引用的文件（同一文件可能被别的记录引用：存储按 sha256 去重）。
"""

import logging
from dataclasses import dataclass

from .config import RecordsConfig
from .ports import Clock, FileStore, UnitOfWorkFactory

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PurgeResult:
    """清理了几条记录、几个文件。"""

    records: int
    files: int


class PurgeDeletedRecords:
    """每日维护调用。"""

    def __init__(
        self, uow: UnitOfWorkFactory, files: FileStore, clock: Clock, config: RecordsConfig
    ) -> None:
        self._uow = uow
        self._files = files
        self._clock = clock
        self._config = config

    async def __call__(self) -> PurgeResult:
        """执行。"""
        cutoff = self._clock.now() - self._config.deleted_retention
        async with self._uow() as uow:
            purged_records, file_ids = await uow.records.purge_deleted(cutoff)
            await uow.commit()
        removed = 0
        for file_id in sorted(set(file_ids)):
            async with self._uow() as uow:
                referenced = await uow.records.is_file_referenced(file_id)
            if not referenced and await self._files.delete(file_id):
                removed += 1
        if purged_records or removed:
            logger.info("清理已删除的记录 %s 条、文件 %s 个", purged_records, removed)
        return PurgeResult(records=purged_records, files=removed)
