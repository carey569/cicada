"""每日维护任务 ``platform.maintenance``：清理未挂接文件、无主文件、临时文件、旧任务、旧事件。

由 CronSource 每天 04:00（用户时区）入队，单并发；``cicada maintenance`` 可以立即执行一次。
各领域可以通过 ``DomainModule.maintenance_steps`` 追加自己的清理步骤（例如清理已删除记录的文件）。
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.clock import Clock
from cicada.platform.files import FileStorage, remove_empty_dirs, storage_path_for
from cicada.platform.jobs import JobContext, JobHandler
from cicada.platform.wakeup import CronEntry

logger = logging.getLogger(__name__)

MAINTENANCE_JOB_TYPE = "platform.maintenance"
MAINTENANCE_CRON = CronEntry(
    name="platform.maintenance", schedule="0 4 * * *", job_type=MAINTENANCE_JOB_TYPE
)
SUCCEEDED_JOB_RETENTION = timedelta(days=7)
FAILED_JOB_RETENTION = timedelta(days=30)
STALE_FILE_AGE = timedelta(hours=24)


@dataclass(frozen=True)
class MaintenanceResult:
    """一个清理步骤的结果。"""

    name: str
    rows: int = 0
    bytes: int = 0
    detail: str = ""


type MaintenanceStep = Callable[[], Awaitable[MaintenanceResult]]
"""领域追加的清理步骤：无参数的 async 函数，返回清理结果；出错只记日志，不影响其它步骤。"""


def _unlink_old_files(root: Path, cutoff: datetime, keep: frozenset[str] | None) -> tuple[int, int]:
    """删除 root 下修改时间早于 cutoff 的文件（文件名在 keep 里的保留）；返回 (个数, 字节)。"""
    if not root.exists():
        return 0, 0
    count = size = 0
    cutoff_ts = cutoff.timestamp()
    for path in root.rglob("*"):
        if not path.is_file() or (keep is not None and path.name in keep):
            continue
        stat = path.stat()
        if stat.st_mtime >= cutoff_ts:
            continue
        path.unlink(missing_ok=True)
        count += 1
        size += stat.st_size
    remove_empty_dirs(root)
    return count, size


class Maintenance:
    """每日维护。"""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        files: FileStorage,
        *,
        clock: Clock,
        file_pending_ttl: timedelta,
        events_retention_days: int = 0,
        steps: Sequence[MaintenanceStep] = (),
    ) -> None:
        self._session_factory = session_factory
        self._files = files
        self._clock = clock
        self._file_pending_ttl = file_pending_ttl
        self._events_retention_days = events_retention_days
        self._steps: list[MaintenanceStep] = list(steps)

    def add_steps(self, steps: Sequence[MaintenanceStep]) -> None:
        """追加领域提供的清理步骤。"""
        self._steps.extend(steps)

    def job_handler(self) -> JobHandler:
        """``platform.maintenance`` 的任务处理器。"""
        return JobHandler(
            type=MAINTENANCE_JOB_TYPE,
            run=self._run_job,
            concurrency=1,
            timeout=timedelta(minutes=30),
            max_attempts=3,
        )

    async def _run_job(self, ctx: JobContext) -> None:
        await self.run()

    async def run(self) -> list[MaintenanceResult]:
        """执行全部清理步骤；每一步记一条日志。"""
        builtin: list[MaintenanceStep] = [
            self.clean_pending_files,
            self.clean_orphan_files,
            self.clean_temp_files,
            self.clean_old_jobs,
            self.clean_old_events,
        ]
        results: list[MaintenanceResult] = []
        for step in [*builtin, *self._steps]:
            try:
                result = await step()
            except Exception:
                logger.exception("维护步骤出错: %s", getattr(step, "__name__", step))
                continue
            logger.info(
                "维护 %s：%s 行，%s 字节",
                result.name,
                result.rows,
                result.bytes,
                extra={"step": result.name, "rows": result.rows, "bytes": result.bytes},
            )
            results.append(result)
        return results

    async def clean_pending_files(self) -> MaintenanceResult:
        """删除超过有效期仍未挂接的文件（行和磁盘文件）。"""
        cutoff = self._clock.now() - self._file_pending_ttl
        async with self._session_factory() as session, session.begin():
            rows = (
                await session.execute(
                    text(
                        "DELETE FROM files WHERE status = 'pending' AND created_at < :cutoff "
                        "RETURNING sha256, size"
                    ),
                    {"cutoff": cutoff},
                )
            ).all()
        for row in rows:
            path = self._files.files_dir / storage_path_for(str(row.sha256))
            await asyncio.to_thread(path.unlink, missing_ok=True)
        return MaintenanceResult(
            "pending_files", rows=len(rows), bytes=sum(int(r.size) for r in rows)
        )

    async def clean_orphan_files(self) -> MaintenanceResult:
        """删除 ``files/`` 下没有对应记录、且超过 24 小时的文件。"""
        async with self._session_factory() as session:
            known = frozenset(
                str(r.sha256) for r in await session.execute(text("SELECT sha256 FROM files"))
            )
        cutoff = self._clock.now() - STALE_FILE_AGE
        count, size = await asyncio.to_thread(
            _unlink_old_files, self._files.files_dir, cutoff, known
        )
        return MaintenanceResult("orphan_files", rows=count, bytes=size)

    async def clean_temp_files(self) -> MaintenanceResult:
        """删除 ``tmp/`` 下超过 24 小时的文件。"""
        cutoff = self._clock.now() - STALE_FILE_AGE
        count, size = await asyncio.to_thread(_unlink_old_files, self._files.tmp_dir, cutoff, None)
        return MaintenanceResult("temp_files", rows=count, bytes=size)

    async def clean_old_jobs(self) -> MaintenanceResult:
        """删除成功超过 7 天、失败或取消超过 30 天的任务。"""
        now = self._clock.now()
        async with self._session_factory() as session, session.begin():
            result = await session.execute(
                text(
                    "DELETE FROM jobs WHERE "
                    "(status = 'succeeded' AND finished_at < :succeeded_cutoff) OR "
                    "(status IN ('failed', 'cancelled') AND finished_at < :failed_cutoff) "
                    "RETURNING id"
                ),
                {
                    "succeeded_cutoff": now - SUCCEEDED_JOB_RETENTION,
                    "failed_cutoff": now - FAILED_JOB_RETENTION,
                },
            )
            count = len(result.all())
        return MaintenanceResult("old_jobs", rows=count)

    async def clean_old_events(self) -> MaintenanceResult:
        """设置了保留天数时，删除更早的事件。"""
        if self._events_retention_days <= 0:
            return MaintenanceResult("old_events", detail="永久保留")
        cutoff = self._clock.now() - timedelta(days=self._events_retention_days)
        async with self._session_factory() as session, session.begin():
            result = await session.execute(
                text("DELETE FROM events WHERE created_at < :cutoff RETURNING id"),
                {"cutoff": cutoff},
            )
            count = len(result.all())
        return MaintenanceResult("old_events", rows=count)
