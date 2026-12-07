"""worker 唤醒循环：睡到最近的截止时间，或被 PostgreSQL 的 NOTIFY 提前叫醒（总方案 §4.9）。

没有待办时主循环阻塞在等待上，不查库、不占 CPU。组成部分：

- ``WakeupListener``：一条独立于连接池的 asyncpg 连接，只做 ``LISTEN cicada_wakeup``，断线自动重连，
  重连后唤醒主循环全量重算（断线期间的通知已丢失）。
- ``DeadlineSource``：截止时间来源接口。平台自带 ``JobsSource``（任务）和 ``CronSource``（定时项），
  各领域可以提供自己的（例如提醒的 ``RemindersSource``）。
- ``JobExecutor``：执行池，全局并发 + 按类型并发，超时、重试、退避、优雅退出。
- ``Worker``：主循环。
"""

import asyncio
import contextlib
import logging
import os
import signal
import socket
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg
from croniter import croniter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.clock import Clock
from cicada.platform.jobs import (
    WORKER_LOCK_NAMESPACE,
    ClaimedJob,
    JobContext,
    JobHandler,
    JobHandlerRegistry,
    JobStore,
    PermanentJobError,
    RetryLater,
    SqlJobQueue,
    backoff_delay,
    format_error,
)
from cicada.platform.jsonvalue import JsonValue
from cicada.platform.logging import bind_log_context
from cicada.platform.settings_store import (
    DEFAULT_TIMEZONE,
    USER_TIMEZONE_KEY,
    cron_last_run_key,
    get_setting,
    set_setting,
)

logger = logging.getLogger(__name__)

WAKEUP_CHANNEL = "cicada_wakeup"
LISTEN_APPLICATION_NAME = "cicada-worker-listen"
"""LISTEN 连接的 ``application_name``；``cicada healthcheck --worker`` 和系统状态靠它判断 worker 是否在线。"""

type Hook = Callable[[], Awaitable[None]]


def make_worker_id() -> str:
    """worker 实例 ID：``主机名-pid-随机``，写进 ``jobs.locked_by``。"""
    host = socket.gethostname()[:24] or "worker"
    return f"{host}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


async def is_worker_online(session_factory: async_sessionmaker[AsyncSession]) -> bool:
    """是否有 worker 在线（``pg_stat_activity`` 里有 LISTEN 连接）。worker 空闲时不写心跳。"""
    async with session_factory() as session:
        count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE application_name = :name AND datname = current_database()"
                ),
                {"name": LISTEN_APPLICATION_NAME},
            )
        ).scalar_one()
    return int(count) > 0


# ---------------------------------------------------------------------------
# 截止时间来源
# ---------------------------------------------------------------------------


class DeadlineSource(Protocol):
    """截止时间来源。各领域实现它来接入 worker（例如提醒到点推送）。"""

    @property
    def name(self) -> str:
        """来源名，用于日志和出错暂缓。"""
        ...

    async def run_due(self, now: datetime) -> None:
        """处理所有已到期的事。必须把到期的事处理掉或推迟，否则主循环会立刻再次醒来。"""
        ...

    async def next_deadline(self) -> datetime | None:
        """下一件事的时间（带时区）；没有待办返回 None。"""
        ...


# ---------------------------------------------------------------------------
# LISTEN 连接
# ---------------------------------------------------------------------------


class WakeupListener:
    """一条独立于连接池的 asyncpg 连接，只做 LISTEN；断线后自动重连。"""

    def __init__(
        self,
        dsn: str,
        *,
        worker_id: str | None = None,
        application_name: str = LISTEN_APPLICATION_NAME,
        channel: str = WAKEUP_CHANNEL,
        reconnect_initial_delay: float = 1.0,
        reconnect_max_delay: float = 30.0,
    ) -> None:
        self._dsn = dsn
        self._worker_id = worker_id
        self._application_name = application_name
        self._channel = channel
        self._reconnect_initial = reconnect_initial_delay
        self._reconnect_max = reconnect_max_delay
        self._conn: Any = None
        self._closing = False
        self._reconnect_task: asyncio.Task[None] | None = None
        self._on_notify: Callable[[], None] = lambda: None
        self._on_reconnect: Callable[[], None] = lambda: None

    @property
    def connected(self) -> bool:
        """LISTEN 连接当前是否可用。"""
        return self._conn is not None and not self._conn.is_closed()

    async def start(
        self, *, on_notify: Callable[[], None], on_reconnect: Callable[[], None]
    ) -> None:
        """建立连接并开始 LISTEN；连不上时直接抛出（worker 启动失败）。"""
        self._on_notify = on_notify
        self._on_reconnect = on_reconnect
        self._closing = False
        await self._connect()

    async def _connect(self) -> None:
        conn = await asyncpg.connect(
            self._dsn, server_settings={"application_name": self._application_name}
        )
        try:
            if self._worker_id is not None:
                # 在线标记：连接断开时自动释放，用于回收已经不在的 worker 留下的任务。
                await conn.execute(
                    "SELECT pg_try_advisory_lock($1, hashtext($2))",
                    WORKER_LOCK_NAMESPACE,
                    self._worker_id,
                )
            conn.add_termination_listener(self._on_terminated)
            await conn.add_listener(self._channel, self._handle)
        except BaseException:
            conn.terminate()
            raise
        self._conn = conn
        logger.info("LISTEN %s 已连接", self._channel)

    def _handle(self, conn: object, pid: int, channel: str, payload: str) -> None:
        logger.debug("收到唤醒通知", extra={"channel": channel, "source_table": payload})
        self._on_notify()

    def _on_terminated(self, conn: object) -> None:
        if self._closing or conn is not self._conn:
            return
        logger.warning("LISTEN 连接断开，开始重连")
        self._conn = None
        if self._reconnect_task is None or self._reconnect_task.done():
            self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_forever())

    async def _reconnect_forever(self) -> None:
        delay = self._reconnect_initial
        while not self._closing:
            try:
                await self._connect()
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError):
                logger.warning("LISTEN 连接重连失败，%s 秒后重试", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._reconnect_max)
                continue
            logger.info("LISTEN 连接已恢复，全量重算")
            self._on_reconnect()
            return

    async def close(self) -> None:
        """停止重连并关闭连接。"""
        self._closing = True
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reconnect_task
            self._reconnect_task = None
        conn, self._conn = self._conn, None
        if conn is not None and not conn.is_closed():
            try:
                await asyncio.wait_for(conn.close(), timeout=5)
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError):
                conn.terminate()


# ---------------------------------------------------------------------------
# 执行池
# ---------------------------------------------------------------------------


class JobExecutor:
    """任务执行池：全局并发上限 + 每种类型的并发上限。每个任务是一个 asyncio task。"""

    def __init__(
        self,
        store: JobStore,
        registry: JobHandlerRegistry,
        *,
        worker_id: str,
        concurrency: int,
        clock: Clock,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency 至少为 1")
        self.store = store
        self.registry = registry
        self.worker_id = worker_id
        self.concurrency = concurrency
        self._clock = clock
        self._tasks: set[asyncio.Task[None]] = set()
        self._running_by_type: Counter[str] = Counter()
        self._aborted: list[ClaimedJob] = []
        self._on_job_done: Callable[[], None] = lambda: None

    def set_on_job_done(self, callback: Callable[[], None]) -> None:
        """任务结束（无论成败）时的回调；Worker 用它唤醒主循环认领下一个。"""
        self._on_job_done = callback

    @property
    def running(self) -> int:
        """执行中的任务数。"""
        return len(self._tasks)

    @property
    def free_slots(self) -> int:
        """全局空闲槽位。"""
        return max(self.concurrency - len(self._tasks), 0)

    def free_by_type(self) -> dict[str, int]:
        """每种类型的空闲槽位（全局没有空槽时为空）。"""
        if self.free_slots == 0:
            return {}
        return {
            h.type: h.concurrency - self._running_by_type[h.type]
            for h in self.registry.handlers()
            if h.concurrency - self._running_by_type[h.type] > 0
        }

    def claimable_types(self) -> list[str]:
        """当前还能认领的任务类型。"""
        return list(self.free_by_type())

    def timeouts(self) -> dict[str, timedelta]:
        """各类型的超时。"""
        return {h.type: h.timeout for h in self.registry.handlers()}

    def max_attempts(self) -> dict[str, int | None]:
        """各类型处理器指定的最多执行次数。"""
        return {h.type: h.max_attempts for h in self.registry.handlers()}

    async def claim_and_start(self, now: datetime) -> int:
        """按空闲槽位认领已到期任务并开始执行；返回认领数。"""
        free = self.free_by_type()
        if not free:
            return 0
        jobs = await self.store.claim(self.worker_id, free, self.free_slots, now)
        for job in jobs:
            self._running_by_type[job.type] += 1
            task = asyncio.create_task(self._run(job), name=f"job-{job.id}")
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return len(jobs)

    async def _run(self, job: ClaimedJob) -> None:
        handler = self.registry.get(job.type)
        try:
            with bind_log_context(
                request_id=f"job-{job.id}", job_id=str(job.id), job_type=job.type
            ):
                if handler is None:  # 认领时已按类型过滤，这里只是防御
                    await self.store.mark_failed(
                        job, self.worker_id, error=f"没有处理器: {job.type}", now=self._clock.now()
                    )
                    return
                await self._execute(job, handler)
        finally:
            self._running_by_type[job.type] -= 1
            self._on_job_done()

    async def _execute(self, job: ClaimedJob, handler: JobHandler) -> None:
        max_attempts = handler.max_attempts or job.max_attempts
        ctx = JobContext(
            job_id=job.id,
            type=job.type,
            payload=job.payload,
            attempt=job.attempts,
            max_attempts=max_attempts,
        )
        started = asyncio.get_running_loop().time()
        try:
            async with asyncio.timeout(handler.timeout.total_seconds()):
                await handler.run(ctx)
        except asyncio.CancelledError:
            # 只有优雅退出时会被外部取消：记下来，由 drain() 放回排队。
            self._aborted.append(job)
            raise
        except RetryLater as retry:
            await self._persist(
                self.store.mark_retry(
                    job,
                    self.worker_id,
                    run_after=self._clock.now() + retry.delay,
                    error=None,
                    refund_attempt=True,
                    now=self._clock.now(),
                )
            )
            logger.info("任务稍后重试", extra={"delay_seconds": retry.delay.total_seconds()})
        except PermanentJobError as err:
            logger.warning("任务失败（不可重试）: %s", format_error(err))
            await self._fail(job, handler, ctx, err)
        except Exception as err:
            if job.attempts >= max_attempts:
                logger.exception("任务失败，已达最多执行次数 %s", max_attempts)
                await self._fail(job, handler, ctx, err)
            else:
                delay = backoff_delay(job.attempts)
                logger.warning(
                    "任务失败，%.0f 秒后重试: %s",
                    delay.total_seconds(),
                    format_error(err),
                    exc_info=err,
                )
                await self._persist(
                    self.store.mark_retry(
                        job,
                        self.worker_id,
                        run_after=self._clock.now() + delay,
                        error=format_error(err),
                        refund_attempt=False,
                        now=self._clock.now(),
                    )
                )
        else:
            await self._persist(self.store.mark_succeeded(job, self.worker_id, self._clock.now()))
            elapsed_ms = round((asyncio.get_running_loop().time() - started) * 1000)
            logger.info("任务完成", extra={"duration_ms": elapsed_ms})

    async def _fail(
        self, job: ClaimedJob, handler: JobHandler, ctx: JobContext, err: BaseException
    ) -> None:
        updated = await self._persist(
            self.store.mark_failed(
                job, self.worker_id, error=format_error(err), now=self._clock.now()
            )
        )
        if updated and handler.on_final_failure is not None:
            try:
                await handler.on_final_failure(ctx, err)
            except Exception:
                logger.exception("on_final_failure 回调出错")

    async def _persist(self, operation: Awaitable[bool]) -> bool:
        """写回任务结果；写不进去（数据库暂时不可用）时记日志，任务之后会被当作卡死回收。"""
        try:
            updated = await operation
        except Exception:
            logger.exception("写回任务结果失败")
            return False
        if not updated:
            logger.warning("任务已被回收或改动，忽略本次结果")
        return updated

    async def wait_idle(self) -> None:
        """等待当前所有执行中的任务结束（测试和命令行用）。"""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def recover_orphans(self) -> list[int]:
        """启动时回收：不属于任何在线 worker 的执行中任务改回排队。"""
        recovered = await self.store.recover_orphans(self._clock.now())
        if recovered:
            logger.warning("回收上次异常退出遗留的任务 %s", recovered)
        return recovered

    async def drain(self, grace: timedelta) -> None:
        """优雅退出：等执行中的任务结束，超过宽限期的取消并放回排队（这次不算执行）。"""
        tasks = set(self._tasks)
        if tasks:
            logger.info("等待 %s 个执行中的任务结束", len(tasks))
            _done, pending = await asyncio.wait(tasks, timeout=grace.total_seconds())
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        aborted, self._aborted = self._aborted, []
        for job in aborted:
            released = await self._persist(
                self.store.release(job, self.worker_id, self._clock.now())
            )
            if released:
                logger.warning("任务 %s 未在宽限期内完成，已放回排队", job.id)


class JobsSource:
    """任务队列这个截止时间来源：认领到期任务、回收卡死任务、标记没有处理器的任务。"""

    name = "jobs"

    def __init__(self, executor: JobExecutor) -> None:
        self._executor = executor
        self._store = executor.store

    async def run_due(self, now: datetime) -> None:
        """处理到期的任务。"""
        for job_id, job_type in await self._store.fail_unknown_types(
            self._executor.registry.types(), now
        ):
            logger.error("任务 %s 的类型 %s 没有处理器，已标为失败", job_id, job_type)
        await self._store.reclaim_stuck(
            self._executor.timeouts(), self._executor.max_attempts(), now
        )
        await self._executor.claim_and_start(now)

    async def next_deadline(self) -> datetime | None:
        """min(下一个可认领任务的 run_after, 最早卡死时间)；执行器没有空槽时不计入排队任务。"""
        candidates = [
            await self._store.next_stuck_deadline(self._executor.timeouts()),
            await self._store.next_run_after(
                self._executor.claimable_types(), self._executor.registry.types()
            ),
        ]
        return min((c for c in candidates if c is not None), default=None)


# ---------------------------------------------------------------------------
# 定时项
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CronEntry:
    """一个定时项：到点入队一个任务。

    Attributes:
        name: 唯一名字，例如 ``platform.maintenance``。
        schedule: cron 表达式，按 ``user.timezone`` 解释，例如 ``"0 4 * * *"``。
        job_type: 到点后入队的任务类型。
        payload: 任务载荷。
        catch_up: worker 停机错过了计划时间时，启动后是否补跑一次（只补一次）。
    """

    name: str
    schedule: str
    job_type: str
    payload: Mapping[str, JsonValue] = field(default_factory=dict)
    catch_up: bool = True

    def __post_init__(self) -> None:
        """校验 cron 表达式。"""
        if not croniter.is_valid(self.schedule):
            raise ValueError(f"cron 表达式不合法: {self.schedule!r}")


class CronSource:
    """定时项这个截止时间来源：到点入队对应任务，上次执行时间存 ``settings``。

    - 第一次见到某个定时项时只记下基准时间，不补跑。
    - 停机错过：``catch_up=True`` 时补跑一次；否则只有迟到不超过 ``misfire_grace`` 才执行。
    - 入队用 ``dedupe_key=<name>:<计划时间>``，多个 worker 同时触发也只入队一次。
    """

    name = "cron"

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        entries: Sequence[CronEntry],
        *,
        clock: Clock,
        misfire_grace: timedelta = timedelta(minutes=1),
    ) -> None:
        names = [e.name for e in entries]
        if len(names) != len(set(names)):
            raise ValueError(f"定时项重名: {names}")
        self._session_factory = session_factory
        self._entries = list(entries)
        self._clock = clock
        self._misfire_grace = misfire_grace

    async def _timezone(self, session: AsyncSession) -> ZoneInfo:
        value = await get_setting(session, USER_TIMEZONE_KEY)
        name = value if isinstance(value, str) and value else DEFAULT_TIMEZONE
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("user.timezone 不合法: %s，按 %s 处理", name, DEFAULT_TIMEZONE)
            return ZoneInfo(DEFAULT_TIMEZONE)

    @staticmethod
    def _previous_fire(schedule: str, now: datetime, tz: ZoneInfo) -> datetime:
        """不晚于 now 的最近一次计划时间（UTC）。"""
        local = now.astimezone(tz) + timedelta(microseconds=1)
        prev: datetime = croniter(schedule, local).get_prev(datetime)
        return prev.astimezone(now.tzinfo)

    @staticmethod
    def _next_fire(schedule: str, after: datetime, tz: ZoneInfo) -> datetime:
        """晚于 after 的下一次计划时间（UTC）。"""
        nxt: datetime = croniter(schedule, after.astimezone(tz)).get_next(datetime)
        return nxt.astimezone(after.tzinfo)

    async def run_due(self, now: datetime) -> None:
        """到点的定时项入队对应任务。"""
        for entry in self._entries:
            async with self._session_factory() as session, session.begin():
                tz = await self._timezone(session)
                key = cron_last_run_key(entry.name)
                await session.execute(
                    text(
                        "INSERT INTO settings (key, value) VALUES (:key, 'null'::jsonb) "
                        "ON CONFLICT (key) DO NOTHING"
                    ),
                    {"key": key},
                )
                raw = (
                    await session.execute(
                        text("SELECT value FROM settings WHERE key = :key FOR UPDATE"), {"key": key}
                    )
                ).scalar_one()
                prev = self._previous_fire(entry.schedule, now, tz)
                last = datetime.fromisoformat(raw) if isinstance(raw, str) else None
                if last is not None and prev <= last:
                    continue
                if last is None:
                    logger.info("定时项 %s 首次登记，下次在 %s 之后", entry.name, prev.isoformat())
                elif entry.catch_up or now - prev <= self._misfire_grace:
                    job_id = await SqlJobQueue(session).enqueue(
                        entry.job_type, entry.payload, dedupe_key=f"{entry.name}:{prev.isoformat()}"
                    )
                    logger.info("定时项 %s 到点，入队任务 %s", entry.name, job_id)
                else:
                    logger.warning("定时项 %s 错过了 %s，不补跑", entry.name, prev.isoformat())
                await set_setting(session, key, prev.isoformat())

    async def next_deadline(self) -> datetime | None:
        """所有定时项中最近的下一次时间（未登记过的定时项视为立即到期，以便登记基准）。"""
        if not self._entries:
            return None
        now = self._clock.now()
        deadlines: list[datetime] = []
        async with self._session_factory() as session:
            tz = await self._timezone(session)
            for entry in self._entries:
                raw = await get_setting(session, cron_last_run_key(entry.name))
                if not isinstance(raw, str):
                    deadlines.append(now)
                    continue
                deadlines.append(self._next_fire(entry.schedule, datetime.fromisoformat(raw), tz))
        return min(deadlines)


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------

_MIN_WAIT_SECONDS = 0.01
"""截止时间已过仍要等的最短时间：避免来源实现有误时主循环空转占满 CPU。"""


class Worker:
    """worker 主循环：处理各来源到期的事，然后睡到最近的截止时间或被通知唤醒。"""

    def __init__(
        self,
        listener: WakeupListener,
        sources: Sequence[DeadlineSource],
        executor: JobExecutor,
        *,
        clock: Clock,
        shutdown_grace: timedelta,
        on_startup: Sequence[Hook] = (),
        on_shutdown: Sequence[Hook] = (),
        source_backoff_initial: timedelta = timedelta(seconds=5),
        source_backoff_max: timedelta = timedelta(minutes=5),
    ) -> None:
        names = [s.name for s in sources]
        if len(names) != len(set(names)):
            raise ValueError(f"截止时间来源重名: {names}")
        self.listener = listener
        self.sources = list(sources)
        self.executor = executor
        self._clock = clock
        self._shutdown_grace = shutdown_grace
        self._on_startup = list(on_startup)
        self._on_shutdown = list(on_shutdown)
        self._backoff_initial = source_backoff_initial
        self._backoff_max = source_backoff_max
        self._wake = asyncio.Event()
        self._stopping = False
        self._source_paused_until: dict[str, datetime] = {}
        self._source_backoff: dict[str, timedelta] = {}
        self.ready = asyncio.Event()
        """启动完成（LISTEN 已连接、进入主循环）后置位，测试和健康检查用。"""
        self.iterations = 0
        """主循环转了多少圈，测试用来确认没有空转。"""

    def stop_requested(self) -> bool:
        """是否已经请求退出。"""
        return self._stopping

    def wake(self) -> None:
        """唤醒主循环重新计算。"""
        self._wake.set()

    def stop(self) -> None:
        """请求优雅退出（SIGTERM / SIGINT 处理器调用）。"""
        self._stopping = True
        self._wake.set()

    def install_signal_handlers(self) -> None:
        """收到 SIGTERM / SIGINT 时优雅退出。"""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop)

    async def run(self) -> None:
        """启动并运行主循环，直到 ``stop()``；退出前完成优雅退出。"""
        self.executor.set_on_job_done(self._wake.set)
        try:
            for hook in self._on_startup:
                await hook()
            await self.executor.recover_orphans()
            await self.listener.start(on_notify=self._wake.set, on_reconnect=self._wake.set)
            logger.info("worker 已启动", extra={"worker_id": self.executor.worker_id})
            self.ready.set()
            while not self.stop_requested():
                self._wake.clear()  # 先清标志再查库：查库期间来的通知不会丢
                self.iterations += 1
                now = self._clock.now()
                for source in self.sources:
                    if self.stop_requested():
                        break
                    if self._is_paused(source.name, now):
                        continue
                    try:
                        await source.run_due(now)
                        self._resume(source.name)
                    except Exception:
                        logger.exception("截止时间来源出错", extra={"source": source.name})
                        self._pause(source.name, now)
                if self.stop_requested():
                    break
                await self._sleep_until(await self._next_deadline())
        finally:
            await self._shutdown()

    def _is_paused(self, name: str, now: datetime) -> bool:
        until = self._source_paused_until.get(name)
        return until is not None and now < until

    def _pause(self, name: str, now: datetime) -> None:
        backoff = self._source_backoff.get(name)
        backoff = self._backoff_initial if backoff is None else min(backoff * 2, self._backoff_max)
        self._source_backoff[name] = backoff
        self._source_paused_until[name] = now + backoff
        logger.warning("截止时间来源 %s 暂缓 %.0f 秒", name, backoff.total_seconds())

    def _resume(self, name: str) -> None:
        self._source_backoff.pop(name, None)
        self._source_paused_until.pop(name, None)

    async def _next_deadline(self) -> datetime | None:
        deadlines: list[datetime] = []
        now = self._clock.now()
        for source in self.sources:
            if self._is_paused(source.name, now):
                deadlines.append(self._source_paused_until[source.name])
                continue
            try:
                deadline = await source.next_deadline()
            except Exception:
                logger.exception("计算截止时间出错", extra={"source": source.name})
                self._pause(source.name, now)
                deadlines.append(self._source_paused_until[source.name])
                continue
            if deadline is not None:
                deadlines.append(deadline)
        return min(deadlines, default=None)

    async def _sleep_until(self, deadline: datetime | None) -> None:
        if deadline is None:
            timeout = None
        else:
            timeout = max((deadline - self._clock.now()).total_seconds(), _MIN_WAIT_SECONDS)
        try:
            async with asyncio.timeout(timeout):
                await self._wake.wait()
        except TimeoutError:
            pass

    async def _shutdown(self) -> None:
        logger.info("worker 正在退出")
        try:
            await self.executor.drain(self._shutdown_grace)
        finally:
            await self.listener.close()
            for hook in reversed(self._on_shutdown):
                try:
                    await hook()
                except Exception:
                    logger.exception("退出时清理出错")
            logger.info("worker 已退出")
