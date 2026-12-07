"""worker 唤醒循环：NOTIFY 唤醒、截止时间唤醒、空闲不查库、满载不空转、来源出错暂缓、
LISTEN 断线重连后全量重算、优雅退出、启动回收、定时项。"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from sqlalchemy import text

from cicada.bootstrap import build_runtime
from cicada.platform.clock import Clock
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.jobs import JobContext, JobHandler, JobQueueWriter, JobStore
from cicada.platform.modules import BuildContext, DomainModule
from cicada.platform.settings_store import SettingsStore, cron_last_run_key
from cicada.platform.wakeup import (
    LISTEN_APPLICATION_NAME,
    CronEntry,
    CronSource,
    DeadlineSource,
    JobExecutor,
    JobsSource,
    WakeupListener,
    Worker,
    is_worker_online,
    make_worker_id,
)
from cicada.worker import create_worker
from tests.fakes import FakeClock

JOB_TYPE = "test.run"
type Run = Callable[[JobContext], Awaitable[None]]


def make_module(
    handlers: Sequence[JobHandler] = (), sources: Sequence[DeadlineSource] = ()
) -> Callable[[BuildContext], DomainModule]:
    def build(ctx: BuildContext) -> DomainModule:
        return DomainModule(name="wakeuptest", job_handlers=handlers, deadline_sources=sources)

    return build


def build_test_worker(
    settings: Settings,
    handlers: Sequence[JobHandler] = (),
    *,
    sources: Sequence[DeadlineSource] = (),
    concurrency: int = 4,
    shutdown_grace: timedelta = timedelta(seconds=5),
    backoff: timedelta = timedelta(seconds=5),
    listener_factory: Callable[[str, str], WakeupListener] | None = None,
) -> Worker:
    """与 create_worker 相同的组装，但可以调整宽限期、暂缓时间和 LISTEN 连接。"""
    runtime = build_runtime(settings, process="worker", builders=[make_module(handlers, sources)])
    worker_id = make_worker_id()
    executor = JobExecutor(
        JobStore(runtime.database.session_factory),
        runtime.job_handlers(),
        worker_id=worker_id,
        concurrency=concurrency,
        clock=runtime.clock,
    )
    all_sources: list[DeadlineSource] = [
        JobsSource(executor),
        *runtime.deadline_sources(),
        CronSource(runtime.database.session_factory, runtime.cron_entries(), clock=runtime.clock),
    ]
    factory = listener_factory or (lambda dsn, wid: WakeupListener(dsn, worker_id=wid))
    return Worker(
        factory(settings.asyncpg_dsn, worker_id),
        all_sources,
        executor,
        clock=runtime.clock,
        shutdown_grace=shutdown_grace,
        on_startup=[runtime.startup],
        on_shutdown=[runtime.shutdown],
        source_backoff_initial=backoff,
    )


@asynccontextmanager
async def running(worker: Worker) -> AsyncIterator[Worker]:
    task = asyncio.create_task(worker.run())
    ready = asyncio.create_task(worker.ready.wait())
    done, _ = await asyncio.wait({task, ready}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
    if task in done:
        ready.cancel()
        await task  # 启动失败时把异常抛出来
    assert ready in done, "worker 没有在 10 秒内启动"
    await asyncio.sleep(0.2)  # 让启动时的全量计算（定时项登记等）安定下来
    try:
        yield worker
    finally:
        worker.stop()
        await asyncio.wait_for(task, 15)


async def wait_for(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("等待超时")
        await asyncio.sleep(0.01)


async def job_status(database: Database, job_id: int) -> tuple[str, int]:
    async with database.session_factory() as session:
        row = (
            await session.execute(
                text("SELECT status, attempts FROM jobs WHERE id = :id"), {"id": job_id}
            )
        ).one()
    return str(row.status), int(row.attempts)


class Recorder:
    """记录处理器开始执行的时间（事件循环时钟）。"""

    def __init__(self) -> None:
        self.started: list[float] = []

    async def run(self, ctx: JobContext) -> None:
        self.started.append(asyncio.get_running_loop().time())


# ---------------------------------------------------------------------------
# 唤醒
# ---------------------------------------------------------------------------


async def test_notify_wakes_worker(settings: Settings, database: Database) -> None:
    recorder = Recorder()
    worker = create_worker(
        settings, builders=[make_module([JobHandler(type=JOB_TYPE, run=recorder.run)])]
    )
    async with running(worker):
        assert await is_worker_online(database.session_factory)
        queue = JobQueueWriter(database.session_factory)
        enqueued_at = asyncio.get_running_loop().time()
        await queue.enqueue(JOB_TYPE, {})
        await wait_for(lambda: bool(recorder.started))
        assert recorder.started[0] - enqueued_at < 0.5


async def test_deadline_wakes_worker(settings: Settings, database: Database) -> None:
    recorder = Recorder()
    worker = build_test_worker(settings, [JobHandler(type=JOB_TYPE, run=recorder.run)])
    async with running(worker):
        queue = JobQueueWriter(database.session_factory)
        enqueued_at = asyncio.get_running_loop().time()
        await queue.enqueue(JOB_TYPE, {}, run_after=datetime.now(UTC) + timedelta(milliseconds=300))
        await wait_for(lambda: bool(recorder.started))
        elapsed = recorder.started[0] - enqueued_at
        assert 0.3 <= elapsed <= 0.8


async def test_idle_worker_does_not_loop(settings: Settings, database: Database) -> None:
    worker = build_test_worker(settings, [JobHandler(type=JOB_TYPE, run=Recorder().run)])
    async with running(worker):
        before = worker.iterations
        await asyncio.sleep(1.0)
        assert worker.iterations == before


async def test_full_executor_does_not_spin(settings: Settings, database: Database) -> None:
    gate = asyncio.Event()
    started: list[int] = []

    async def blocked(ctx: JobContext) -> None:
        started.append(ctx.job_id)
        await gate.wait()

    worker = build_test_worker(settings, [JobHandler(type=JOB_TYPE, run=blocked)], concurrency=1)
    async with running(worker):
        queue = JobQueueWriter(database.session_factory)
        for i in range(3):
            await queue.enqueue(JOB_TYPE, {"n": i})
        await wait_for(lambda: len(started) == 1)
        await asyncio.sleep(0.1)
        before = worker.iterations
        await asyncio.sleep(0.5)
        assert worker.iterations - before <= 1  # 满载时排队任务不计入截止时间，不空转
        assert len(started) == 1
        gate.set()
        await wait_for(lambda: len(started) == 3, timeout=2)


class FlakySource:
    """前两次 run_due 抛异常；截止时间永远是「现在」。"""

    name = "flaky"

    def __init__(self) -> None:
        self.calls: list[float] = []

    async def run_due(self, now: datetime) -> None:
        self.calls.append(asyncio.get_running_loop().time())
        if len(self.calls) <= 2:
            raise RuntimeError("来源出错")

    async def next_deadline(self) -> datetime | None:
        return None if len(self.calls) > 2 else datetime.now(UTC)


async def test_failing_source_is_backed_off(settings: Settings, database: Database) -> None:
    flaky = FlakySource()
    recorder = Recorder()
    worker = build_test_worker(
        settings,
        [JobHandler(type=JOB_TYPE, run=recorder.run)],
        sources=[flaky],
        backoff=timedelta(milliseconds=200),
    )
    async with running(worker):
        # 出错的来源暂缓期间，其它来源照常工作
        await JobQueueWriter(database.session_factory).enqueue(JOB_TYPE, {})
        await wait_for(lambda: bool(recorder.started))
        await wait_for(lambda: len(flaky.calls) >= 3, timeout=3)
        gaps = [b - a for a, b in zip(flaky.calls, flaky.calls[1:], strict=False)]
        assert gaps[0] >= 0.19  # 第一次出错后暂缓 200ms
        assert gaps[1] >= 0.39  # 第二次翻倍
        assert len(flaky.calls) == 3


class GatedListener(WakeupListener):
    """可以卡住重连的 LISTEN 连接。"""

    def __init__(self, dsn: str, worker_id: str) -> None:
        super().__init__(dsn, worker_id=worker_id, reconnect_initial_delay=0.05)
        self.gate = asyncio.Event()
        self.gate.set()
        self.disconnected = asyncio.Event()

    async def _connect(self) -> None:
        await self.gate.wait()
        await super()._connect()

    def _on_terminated(self, conn: object) -> None:
        self.disconnected.set()
        super()._on_terminated(conn)


async def test_listen_reconnect_recomputes(settings: Settings, database: Database) -> None:
    recorder = Recorder()
    listeners: list[GatedListener] = []

    def factory(dsn: str, worker_id: str) -> WakeupListener:
        listeners.append(GatedListener(dsn, worker_id))
        return listeners[0]

    worker = build_test_worker(
        settings, [JobHandler(type=JOB_TYPE, run=recorder.run)], listener_factory=factory
    )
    async with running(worker):
        listener = listeners[0]
        listener.gate.clear()
        async with database.transaction() as session:
            killed = (
                await session.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE application_name = :name AND datname = current_database()"
                    ),
                    {"name": LISTEN_APPLICATION_NAME},
                )
            ).all()
        assert len(killed) == 1
        await asyncio.wait_for(listener.disconnected.wait(), 5)
        assert not listener.connected
        # 断线期间入队：通知丢失，worker 不会醒
        await JobQueueWriter(database.session_factory).enqueue(JOB_TYPE, {})
        await asyncio.sleep(0.3)
        assert recorder.started == []
        # 恢复连接后全量重算，补上遗漏的任务
        listener.gate.set()
        await wait_for(lambda: bool(recorder.started), timeout=5)
        assert listener.connected


# ---------------------------------------------------------------------------
# 启动与退出
# ---------------------------------------------------------------------------


async def test_startup_recovers_orphaned_jobs(settings: Settings, database: Database) -> None:
    job_id = await JobQueueWriter(database.session_factory).enqueue(JOB_TYPE, {})
    assert job_id is not None
    await JobStore(database.session_factory).claim(
        "dead-worker", {JOB_TYPE: 1}, 1, datetime.now(UTC)
    )
    assert await job_status(database, job_id) == ("running", 1)
    recorder = Recorder()
    worker = build_test_worker(settings, [JobHandler(type=JOB_TYPE, run=recorder.run)])
    async with running(worker):
        await wait_for(lambda: bool(recorder.started))
    assert await job_status(database, job_id) == ("succeeded", 2)


async def test_graceful_shutdown_waits_for_running_job(
    settings: Settings, database: Database
) -> None:
    started = asyncio.Event()

    async def short(ctx: JobContext) -> None:
        started.set()
        await asyncio.sleep(0.3)

    worker = build_test_worker(settings, [JobHandler(type=JOB_TYPE, run=short)])
    async with running(worker):
        job_id = await JobQueueWriter(database.session_factory).enqueue(JOB_TYPE, {})
        await asyncio.wait_for(started.wait(), 5)
    assert job_id is not None
    assert await job_status(database, job_id) == ("succeeded", 1)


async def test_graceful_shutdown_requeues_unfinished_job(
    settings: Settings, database: Database
) -> None:
    started = asyncio.Event()

    async def long(ctx: JobContext) -> None:
        started.set()
        await asyncio.sleep(30)

    worker = build_test_worker(
        settings,
        [JobHandler(type=JOB_TYPE, run=long)],
        shutdown_grace=timedelta(milliseconds=200),
    )
    async with running(worker):
        job_id = await JobQueueWriter(database.session_factory).enqueue(JOB_TYPE, {})
        await asyncio.wait_for(started.wait(), 5)
    assert job_id is not None
    assert await job_status(database, job_id) == ("queued", 0)  # 这次不算执行
    assert not await is_worker_online(database.session_factory)


async def test_worker_refuses_to_start_when_migrations_pending(
    settings: Settings, database: Database
) -> None:
    if not settings.schema_check:
        pytest.skip("只升级了部分迁移，未开启版本检查")
    async with database.transaction() as session:
        versions = [
            str(r.version_num)
            for r in await session.execute(text("SELECT version_num FROM alembic_version"))
        ]
        await session.execute(text("DELETE FROM alembic_version"))
    try:
        worker = build_test_worker(settings)
        with pytest.raises(RuntimeError, match="未执行的迁移"):
            await worker.run()
    finally:
        async with database.transaction() as session:
            for version in versions:
                await session.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": version}
                )


# ---------------------------------------------------------------------------
# 定时项
# ---------------------------------------------------------------------------

SHANGHAI = ZoneInfo("Asia/Shanghai")


def cron_source(database: Database, clock: Clock, *, catch_up: bool = True) -> CronSource:
    entry = CronEntry(
        name="test.daily", schedule="0 4 * * *", job_type="test.daily", catch_up=catch_up
    )
    return CronSource(database.session_factory, [entry], clock=clock)


async def daily_jobs(database: Database) -> list[str]:
    async with database.session_factory() as session:
        rows = await session.execute(
            text("SELECT dedupe_key FROM jobs WHERE type = 'test.daily' ORDER BY id")
        )
        return [str(r.dedupe_key) for r in rows]


def test_cron_entry_validates_schedule() -> None:
    with pytest.raises(ValueError, match="cron"):
        CronEntry(name="x", schedule="every day", job_type="test.daily")


async def test_cron_first_sight_registers_without_running(
    database: Database, fake_clock: FakeClock
) -> None:
    source = cron_source(database, fake_clock)
    assert await source.next_deadline() == fake_clock.now()  # 未登记：立即处理
    await source.run_due(fake_clock.now())
    assert await daily_jobs(database) == []
    # 下次是北京时间明天 04:00
    assert await source.next_deadline() == datetime(2026, 12, 8, 4, 0, tzinfo=SHANGHAI)


async def test_cron_catch_up_runs_once(database: Database, fake_clock: FakeClock) -> None:
    store = SettingsStore(database.session_factory)
    # 上次执行是三天前；现在是北京时间 12-07 10:00，错过了三次
    await store.set(
        cron_last_run_key("test.daily"), datetime(2026, 12, 4, 4, 0, tzinfo=SHANGHAI).isoformat()
    )
    source = cron_source(database, fake_clock)
    deadline = await source.next_deadline()
    assert deadline is not None
    assert deadline < fake_clock.now()
    await source.run_due(fake_clock.now())
    await source.run_due(fake_clock.now())
    jobs = await daily_jobs(database)
    assert len(jobs) == 1
    assert jobs[0] == "test.daily:2026-12-06T20:00:00+00:00"
    assert await source.next_deadline() == datetime(2026, 12, 8, 4, 0, tzinfo=SHANGHAI)
    # 到点再执行一次
    fake_clock.set(datetime(2026, 12, 8, 4, 0, 0, 5000, tzinfo=SHANGHAI))
    await source.run_due(fake_clock.now())
    assert len(await daily_jobs(database)) == 2


async def test_cron_without_catch_up_skips_missed(
    database: Database, fake_clock: FakeClock
) -> None:
    store = SettingsStore(database.session_factory)
    await store.set(
        cron_last_run_key("test.daily"), datetime(2026, 12, 5, 4, 0, tzinfo=SHANGHAI).isoformat()
    )
    source = cron_source(database, fake_clock, catch_up=False)
    await source.run_due(fake_clock.now())
    assert await daily_jobs(database) == []
    # 准点（误差 1 分钟内）仍然执行
    fake_clock.set(datetime(2026, 12, 8, 4, 0, 30, tzinfo=SHANGHAI))
    await source.run_due(fake_clock.now())
    assert len(await daily_jobs(database)) == 1


async def test_cron_follows_user_timezone(database: Database, fake_clock: FakeClock) -> None:
    store = SettingsStore(database.session_factory)
    await store.set("user.timezone", "UTC")
    await store.set(
        cron_last_run_key("test.daily"), datetime(2026, 12, 7, 0, 0, tzinfo=UTC).isoformat()
    )
    source = cron_source(database, fake_clock)
    assert await source.next_deadline() == datetime(2026, 12, 7, 4, 0, tzinfo=UTC)


async def test_maintenance_cron_is_registered_by_default(settings: Settings) -> None:
    runtime = build_runtime(settings, process="worker", builders=[])
    try:
        assert [e.name for e in runtime.cron_entries()] == ["platform.maintenance"]
        assert runtime.job_handlers().get("platform.maintenance") is not None
    finally:
        await runtime.shutdown()


async def test_listener_reports_connection(settings: Settings, database: Database) -> None:
    notified = asyncio.Event()
    listener = WakeupListener(settings.asyncpg_dsn)
    await listener.start(on_notify=notified.set, on_reconnect=lambda: None)
    try:
        assert listener.connected
        conn = await asyncpg.connect(settings.asyncpg_dsn)
        try:
            await conn.execute("SELECT pg_notify('cicada_wakeup', 'manual')")
        finally:
            await conn.close()
        await asyncio.wait_for(notified.wait(), 2)
    finally:
        await listener.close()
    assert not listener.connected
