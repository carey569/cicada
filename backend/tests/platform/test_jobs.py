"""任务队列：入队、去重、认领（并发不重复）、重试退避、RetryLater、失败、超时、卡死回收、管理命令。"""

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from sqlalchemy import text

from cicada.platform.clock import SystemClock
from cicada.platform.config import Settings
from cicada.platform.db import Database, SqlAlchemyUnitOfWork
from cicada.platform.jobs import (
    JobConflictError,
    JobContext,
    JobHandler,
    JobHandlerRegistry,
    JobQueueWriter,
    JobStore,
    PermanentJobError,
    RetryLater,
    backoff_delay,
)
from cicada.platform.wakeup import JobExecutor, JobsSource


async def job_row(database: Database, job_id: int) -> dict[str, object]:
    async with database.session_factory() as session:
        row = (
            await session.execute(text("SELECT * FROM jobs WHERE id = :id"), {"id": job_id})
        ).one()
        return dict(row._mapping)


def make_executor(
    database: Database, *handlers: JobHandler, concurrency: int = 4, worker_id: str = "w1"
) -> JobExecutor:
    return JobExecutor(
        JobStore(database.session_factory),
        JobHandlerRegistry(handlers),
        worker_id=worker_id,
        concurrency=concurrency,
        clock=SystemClock(),
    )


async def run_once(executor: JobExecutor) -> int:
    claimed = await executor.claim_and_start(datetime.now(UTC))
    await executor.wait_idle()
    return claimed


@pytest.fixture
async def listen_conn(settings: Settings, database: Database) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(settings.asyncpg_dsn)
    try:
        yield conn
    finally:
        await conn.close()


async def collect_notifications(conn: asyncpg.Connection) -> list[str]:
    received: list[str] = []
    await conn.add_listener("cicada_wakeup", lambda *args: received.append(args[3]))
    return received


# ---------------------------------------------------------------------------
# 纯逻辑
# ---------------------------------------------------------------------------


def test_backoff_delay_grows_and_is_capped() -> None:
    rng = random.Random(1)  # noqa: S311  固定种子，只为测试抖动范围
    for attempts, base in [(1, 10), (2, 20), (3, 40), (4, 80)]:
        delay = backoff_delay(attempts, rng=rng).total_seconds()
        assert base * 0.8 <= delay <= base * 1.2
    assert backoff_delay(30, rng=rng) <= timedelta(hours=1, minutes=12)


def test_handler_validation() -> None:
    async def run(ctx: JobContext) -> None:
        return None

    with pytest.raises(ValueError, match="格式"):
        JobHandler(type="Records-Process", run=run)
    registry = JobHandlerRegistry([JobHandler(type="records.process", run=run)])
    with pytest.raises(ValueError, match="重复"):
        registry.register(JobHandler(type="records.process", run=run))


# ---------------------------------------------------------------------------
# 入队
# ---------------------------------------------------------------------------


async def test_enqueue_rolled_back_leaves_nothing_and_does_not_notify(
    database: Database, listen_conn: asyncpg.Connection
) -> None:
    received = await collect_notifications(listen_conn)
    async with SqlAlchemyUnitOfWork(database.session_factory) as uow:
        job_id = await uow.jobs.enqueue("records.process", {"record_id": 1})
        assert job_id is not None
        # 不提交，退出时回滚
    await asyncio.sleep(0.2)
    assert received == []
    assert await JobStore(database.session_factory).list_jobs() == []


async def test_enqueue_commit_notifies(database: Database, listen_conn: asyncpg.Connection) -> None:
    received = await collect_notifications(listen_conn)
    async with SqlAlchemyUnitOfWork(database.session_factory) as uow:
        await uow.jobs.enqueue("records.process", {"record_id": 1})
        await uow.jobs.enqueue("records.process", {"record_id": 2})
        await uow.commit()
    for _ in range(50):
        if received:
            break
        await asyncio.sleep(0.01)
    assert received == ["jobs"]  # 同一事务里的两次通知合并为一条


async def test_dedupe_key(database: Database) -> None:
    queue = JobQueueWriter(database.session_factory)
    first = await queue.enqueue("records.process", {"record_id": 1}, dedupe_key="1")
    second = await queue.enqueue("records.process", {"record_id": 1}, dedupe_key="1")
    other_type = await queue.enqueue("records.reindex", {}, dedupe_key="1")
    assert first is not None
    assert second is None
    assert other_type is not None

    async def ok(ctx: JobContext) -> None:
        return None

    executor = make_executor(database, JobHandler(type="records.process", run=ok))
    await run_once(executor)
    assert (await job_row(database, first))["status"] == "succeeded"
    assert await queue.enqueue("records.process", {"record_id": 1}, dedupe_key="1") is not None


async def test_enqueue_validates_arguments(database: Database) -> None:
    queue = JobQueueWriter(database.session_factory)
    with pytest.raises(ValueError, match="格式"):
        await queue.enqueue("bad type", {})
    with pytest.raises(ValueError, match="时区"):
        await queue.enqueue("records.process", {}, run_after=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="JSON"):
        await queue.enqueue("records.process", {"x": object()})


# ---------------------------------------------------------------------------
# 认领
# ---------------------------------------------------------------------------


async def test_concurrent_claims_never_duplicate(database: Database) -> None:
    queue = JobQueueWriter(database.session_factory)
    ids = {await queue.enqueue("records.process", {"n": i}) for i in range(30)}
    stores = [JobStore(database.session_factory) for _ in range(4)]
    now = datetime.now(UTC)

    async def claim_all(store: JobStore, worker: str) -> list[int]:
        got: list[int] = []
        while True:
            jobs = await store.claim(worker, {"records.process": 3}, 3, now)
            if not jobs:
                return got
            got.extend(j.id for j in jobs)

    results = await asyncio.gather(*(claim_all(s, f"w{i}") for i, s in enumerate(stores)))
    claimed = [job_id for result in results for job_id in result]
    assert len(claimed) == len(set(claimed)) == 30
    assert set(claimed) == ids


async def test_claim_respects_priority_run_after_and_type_limits(database: Database) -> None:
    queue = JobQueueWriter(database.session_factory)
    low = await queue.enqueue("records.process", {}, priority=0)
    high = await queue.enqueue("records.process", {}, priority=5)
    later = await queue.enqueue(
        "records.process", {}, run_after=datetime.now(UTC) + timedelta(hours=1)
    )
    other = await queue.enqueue("records.reindex", {})
    now = datetime.now(UTC)
    store = JobStore(database.session_factory)
    jobs = await store.claim("w1", {"records.process": 1, "records.reindex": 1}, 5, now)
    assert sorted(j.id for j in jobs) == sorted([high, other])
    jobs = await store.claim("w1", {"records.process": 5}, 5, now)
    assert [j.id for j in jobs] == [low]
    assert later is not None
    row = await job_row(database, later)
    assert row["status"] == "queued"


async def test_executor_respects_per_type_concurrency(database: Database) -> None:
    queue = JobQueueWriter(database.session_factory)
    for i in range(4):
        await queue.enqueue("records.process", {"n": i})
    gate = asyncio.Event()
    running = 0
    peak = 0

    async def slow(ctx: JobContext) -> None:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await gate.wait()
        running -= 1

    executor = make_executor(
        database, JobHandler(type="records.process", run=slow, concurrency=2), concurrency=4
    )
    assert await executor.claim_and_start(datetime.now(UTC)) == 2
    while running < 2:
        await asyncio.sleep(0.01)
    assert executor.claimable_types() == []
    assert await executor.claim_and_start(datetime.now(UTC)) == 0
    gate.set()
    await executor.wait_idle()
    assert peak == 2


# ---------------------------------------------------------------------------
# 执行结果
# ---------------------------------------------------------------------------


async def _enqueue_one(database: Database, **kwargs: object) -> int:
    job_id = await JobQueueWriter(database.session_factory).enqueue(
        "records.process",
        {"record_id": 1},
        **kwargs,  # type: ignore[arg-type]
    )
    assert job_id is not None
    return job_id


def _handler(run: Callable[[JobContext], Awaitable[None]], **kwargs: object) -> JobHandler:
    return JobHandler(type="records.process", run=run, **kwargs)  # type: ignore[arg-type]


async def test_success(database: Database) -> None:
    job_id = await _enqueue_one(database)
    seen: list[JobContext] = []

    async def run(ctx: JobContext) -> None:
        seen.append(ctx)

    await run_once(make_executor(database, _handler(run)))
    row = await job_row(database, job_id)
    assert row["status"] == "succeeded"
    assert row["finished_at"] is not None
    assert seen[0].payload == {"record_id": 1}
    assert seen[0].attempt == 1
    assert seen[0].max_attempts == 5


async def test_failure_retries_with_backoff(database: Database) -> None:
    job_id = await _enqueue_one(database)

    async def run(ctx: JobContext) -> None:
        raise ConnectionError("网络抖动")

    before = datetime.now(UTC)
    await run_once(make_executor(database, _handler(run)))
    row = await job_row(database, job_id)
    assert row["status"] == "queued"
    assert row["attempts"] == 1
    assert row["locked_by"] is None
    assert "ConnectionError: 网络抖动" in str(row["last_error"])
    delay = (row["run_after"] - before).total_seconds()  # type: ignore[operator]
    assert 7.5 <= delay <= 12.5


async def test_failure_reaches_max_attempts_and_calls_final_failure(database: Database) -> None:
    job_id = await _enqueue_one(database, max_attempts=2)
    failures: list[tuple[int, str]] = []

    async def run(ctx: JobContext) -> None:
        raise ValueError(f"第 {ctx.attempt} 次失败")

    async def on_final_failure(ctx: JobContext, err: BaseException) -> None:
        failures.append((ctx.attempt, str(err)))

    executor = make_executor(database, _handler(run, on_final_failure=on_final_failure))
    await run_once(executor)
    assert (await job_row(database, job_id))["status"] == "queued"
    async with database.transaction() as session:  # 跳过退避等待
        await session.execute(
            text("UPDATE jobs SET run_after = now() WHERE id = :id"), {"id": job_id}
        )
    await run_once(executor)
    row = await job_row(database, job_id)
    assert row["status"] == "failed"
    assert row["attempts"] == 2
    assert failures == [(2, "第 2 次失败")]


async def test_handler_max_attempts_overrides_row(database: Database) -> None:
    job_id = await _enqueue_one(database)

    async def run(ctx: JobContext) -> None:
        raise ValueError("x")

    await run_once(make_executor(database, _handler(run, max_attempts=1)))
    assert (await job_row(database, job_id))["status"] == "failed"


async def test_retry_later_does_not_count_as_attempt(database: Database) -> None:
    job_id = await _enqueue_one(database)

    async def run(ctx: JobContext) -> None:
        raise RetryLater(timedelta(seconds=30))

    before = datetime.now(UTC)
    await run_once(make_executor(database, _handler(run)))
    row = await job_row(database, job_id)
    assert row["status"] == "queued"
    assert row["attempts"] == 0
    assert row["last_error"] is None
    delay = (row["run_after"] - before).total_seconds()  # type: ignore[operator]
    assert 29 <= delay <= 31


async def test_permanent_error_fails_immediately(database: Database) -> None:
    job_id = await _enqueue_one(database)
    called: list[int] = []

    async def run(ctx: JobContext) -> None:
        raise PermanentJobError("文件不存在")

    async def on_final_failure(ctx: JobContext, err: BaseException) -> None:
        called.append(ctx.job_id)

    await run_once(make_executor(database, _handler(run, on_final_failure=on_final_failure)))
    row = await job_row(database, job_id)
    assert row["status"] == "failed"
    assert row["attempts"] == 1
    assert "PermanentJobError: 文件不存在" in str(row["last_error"])
    assert called == [job_id]


async def test_timeout_counts_as_failure(database: Database) -> None:
    job_id = await _enqueue_one(database)

    async def run(ctx: JobContext) -> None:
        await asyncio.sleep(5)

    await run_once(make_executor(database, _handler(run, timeout=timedelta(milliseconds=100))))
    row = await job_row(database, job_id)
    assert row["status"] == "queued"
    assert row["attempts"] == 1
    assert "TimeoutError" in str(row["last_error"])


async def test_unknown_type_is_failed(database: Database) -> None:
    job_id = await JobQueueWriter(database.session_factory).enqueue("ghost.job", {})
    assert job_id is not None

    async def run(ctx: JobContext) -> None:
        return None

    source = JobsSource(make_executor(database, _handler(run)))
    await source.run_due(datetime.now(UTC))
    row = await job_row(database, job_id)
    assert row["status"] == "failed"
    assert row["last_error"] == "没有处理器: ghost.job"


async def test_stuck_job_is_reclaimed(database: Database) -> None:
    job_id = await _enqueue_one(database)
    store = JobStore(database.session_factory)
    long_ago = datetime.now(UTC) - timedelta(minutes=30)
    [job] = await store.claim("dead-worker", {"records.process": 1}, 1, datetime.now(UTC))
    async with database.transaction() as session:
        await session.execute(
            text("UPDATE jobs SET locked_at = :t WHERE id = :id"), {"t": long_ago, "id": job_id}
        )
    timeouts = {"records.process": timedelta(minutes=10)}
    deadline = await store.next_stuck_deadline(timeouts)
    assert deadline == long_ago + timedelta(minutes=11)
    assert await store.reclaim_stuck(timeouts, {}, datetime.now(UTC)) == 1
    row = await job_row(database, job_id)
    assert row["status"] == "queued"
    assert row["locked_by"] is None
    # 旧的执行再写回结果会被防护挡住
    assert not await store.mark_succeeded(job, "dead-worker", datetime.now(UTC))


async def test_recover_orphans_skips_online_workers(database: Database, settings: Settings) -> None:
    queue = JobQueueWriter(database.session_factory)
    dead = await queue.enqueue("records.process", {"n": 1})
    alive = await queue.enqueue("records.process", {"n": 2})
    store = JobStore(database.session_factory)
    now = datetime.now(UTC)
    await store.claim("dead-worker", {"records.process": 1}, 1, now)
    await store.claim("alive-worker", {"records.process": 1}, 1, now)
    lock_conn = await asyncpg.connect(settings.asyncpg_dsn)
    try:
        await lock_conn.execute(
            "SELECT pg_advisory_lock($1, hashtext($2))", 2026120701, "alive-worker"
        )
        recovered = await store.recover_orphans(datetime.now(UTC))
    finally:
        await lock_conn.close()
    assert recovered == [dead]
    assert alive is not None
    assert (await job_row(database, alive))["status"] == "running"


# ---------------------------------------------------------------------------
# 管理
# ---------------------------------------------------------------------------


async def test_admin_retry_cancel_and_counts(database: Database) -> None:
    store = JobStore(database.session_factory)
    queue = JobQueueWriter(database.session_factory)
    failed_id = await _enqueue_one(database, dedupe_key="7")

    async def run(ctx: JobContext) -> None:
        raise PermanentJobError("x")

    await run_once(make_executor(database, _handler(run)))
    assert await store.failed_ids() == [failed_id]
    queued_id = await queue.enqueue("records.reindex", {})
    assert queued_id is not None
    assert await store.counts() == {
        "queued": 1,
        "running": 0,
        "succeeded": 0,
        "failed": 1,
        "cancelled": 0,
    }

    duplicate = await queue.enqueue("records.process", {"record_id": 1}, dedupe_key="7")
    with pytest.raises(JobConflictError):
        await store.retry(failed_id)
    assert duplicate is not None
    assert await store.cancel(duplicate)
    assert await store.retry(failed_id)
    row = await job_row(database, failed_id)
    assert row["status"] == "queued"
    assert row["attempts"] == 0
    assert not await store.retry(failed_id)  # 已经不是失败状态

    assert await store.cancel(queued_id)
    assert not await store.cancel(queued_id)
    listed = await store.list_jobs(status="cancelled")
    assert {j.id for j in listed} == {queued_id, duplicate}
    assert [j.id for j in await store.list_jobs(type="records.reindex")] == [queued_id]
