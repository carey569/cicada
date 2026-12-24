"""基于 PostgreSQL 的任务队列：入队、SKIP LOCKED 认领、退避重试、处理器注册、命令行管理。

- 入队：各领域 app 里定义 ``JobQueue`` 端口，用例里用 UoW 上的 ``uow.jobs``（``SqlJobQueue``，
  与业务数据同一事务，提交时才触发 NOTIFY 唤醒 worker）。
- 执行：worker 按 ``JobHandler`` 登记的类型认领并执行（执行器在 ``wakeup.py``）。
- 任务类型格式 ``<领域>.<动作>``，例如 ``records.process``。
"""

import logging
import random
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import TextClause, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.jsonvalue import JsonValue, dumps_json

logger = logging.getLogger(__name__)

JOB_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
DEFAULT_TIMEOUT = timedelta(minutes=10)
STUCK_GRACE = timedelta(minutes=1)
"""执行中的任务超过「类型超时 + 这个时间」仍未结束，视为卡死并回收。"""
MAX_ERROR_CHARS = 2000
JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
WORKER_LOCK_NAMESPACE = 2026120701
"""worker 在线标记用的 advisory lock 第一个键；第二个键是 ``hashtext(worker_id)``。"""


# ---------------------------------------------------------------------------
# 处理器
# ---------------------------------------------------------------------------


class RetryLater(Exception):  # noqa: N818  名字表达的是「稍后重试」这个动作，不是错误
    """处理器抛出它表示「过一会儿再来」：任务回到排队，``run_after = now + delay``，不算一次失败。"""

    def __init__(self, delay: timedelta, reason: str = "") -> None:
        super().__init__(reason or f"{delay.total_seconds():g} 秒后重试")
        self.delay = delay


class PermanentJobError(Exception):
    """不可重试的失败：任务直接进入 ``failed``。"""


@dataclass(frozen=True)
class JobContext:
    """交给处理器的任务信息。"""

    job_id: int
    type: str
    payload: Mapping[str, JsonValue]
    attempt: int
    """第几次执行，从 1 开始。"""
    max_attempts: int


type JobRun = Callable[[JobContext], Awaitable[None]]
type JobFailureCallback = Callable[[JobContext, BaseException], Awaitable[None]]


@dataclass(frozen=True)
class JobHandler:
    """一种任务类型的处理器。

    Attributes:
        type: 任务类型，``<领域>.<动作>``。
        run: 执行函数；正常返回即成功，抛 ``RetryLater`` / ``PermanentJobError`` / 其它异常见模块说明。
        concurrency: 本类型同时执行的上限。
        timeout: 单次执行的超时，超时按失败处理。
        max_attempts: 最多执行次数；None 时用入队时写入的值（默认 5）。
        on_final_failure: 任务最终失败（不再重试）后调用，用于把业务对象标成失败。
    """

    type: str
    run: JobRun
    concurrency: int = 1
    timeout: timedelta = DEFAULT_TIMEOUT
    max_attempts: int | None = None
    on_final_failure: JobFailureCallback | None = None

    def __post_init__(self) -> None:
        """校验参数。"""
        if not JOB_TYPE_RE.fullmatch(self.type):
            raise ValueError(f"任务类型格式不对（应为 <领域>.<动作>）: {self.type!r}")
        if self.concurrency < 1:
            raise ValueError("concurrency 至少为 1")
        if self.max_attempts is not None and self.max_attempts < 1:
            raise ValueError("max_attempts 至少为 1")


class JobHandlerRegistry:
    """任务类型 → 处理器。"""

    def __init__(self, handlers: Iterable[JobHandler] = ()) -> None:
        self._handlers: dict[str, JobHandler] = {}
        for handler in handlers:
            self.register(handler)

    def register(self, handler: JobHandler) -> None:
        """登记处理器；同一类型重复登记直接报错。"""
        if handler.type in self._handlers:
            raise ValueError(f"任务类型 {handler.type} 重复登记")
        self._handlers[handler.type] = handler

    def get(self, type: str) -> JobHandler | None:
        """按类型取处理器。"""
        return self._handlers.get(type)

    def types(self) -> list[str]:
        """已登记的全部类型。"""
        return list(self._handlers)

    def handlers(self) -> list[JobHandler]:
        """已登记的全部处理器。"""
        return list(self._handlers.values())


def backoff_delay(
    attempts: int,
    *,
    base: timedelta = timedelta(seconds=10),
    cap: timedelta = timedelta(hours=1),
    rng: random.Random | None = None,
) -> timedelta:
    """第 ``attempts`` 次失败后的重试间隔：``min(base × 2^(attempts-1), cap) × 随机 0.8–1.2``。"""
    exponent = max(attempts - 1, 0)
    raw = min(base.total_seconds() * (2**exponent), cap.total_seconds())
    jitter = (rng or random).uniform(0.8, 1.2)
    return timedelta(seconds=raw * jitter)


def format_error(exc: BaseException) -> str:
    """``last_error`` 的内容：异常类型和消息，截断到 2000 字。"""
    message = f"{type(exc).__name__}: {exc}"
    return message[:MAX_ERROR_CHARS]


# ---------------------------------------------------------------------------
# 入队
# ---------------------------------------------------------------------------

_INSERT_JOB = text(
    "INSERT INTO jobs (type, payload, run_after, priority, max_attempts, dedupe_key) "
    "VALUES (:type, CAST(:payload AS jsonb), COALESCE(:run_after, now()), :priority, "
    "COALESCE(:max_attempts, 5), :dedupe_key) "
    "RETURNING id"
)
_INSERT_JOB_DEDUPE = text(
    "INSERT INTO jobs (type, payload, run_after, priority, max_attempts, dedupe_key) "
    "VALUES (:type, CAST(:payload AS jsonb), COALESCE(:run_after, now()), :priority, "
    "COALESCE(:max_attempts, 5), :dedupe_key) "
    "ON CONFLICT (type, dedupe_key) "
    "WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running') DO NOTHING "
    "RETURNING id"
)
_INSERT_JOB_DEDUPE_DEFER = text(
    "INSERT INTO jobs (type, payload, run_after, priority, max_attempts, dedupe_key) "
    "VALUES (:type, CAST(:payload AS jsonb), COALESCE(:run_after, now()), :priority, "
    "COALESCE(:max_attempts, 5), :dedupe_key) "
    "ON CONFLICT (type, dedupe_key) "
    "WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running') "
    "DO UPDATE SET run_after = GREATEST(jobs.run_after, EXCLUDED.run_after), "
    "payload = EXCLUDED.payload "
    "WHERE jobs.status = 'queued' "
    "RETURNING id"
)


def _enqueue_params(
    type: str,
    payload: Mapping[str, object],
    run_after: datetime | None,
    dedupe_key: str | None,
    priority: int,
    max_attempts: int | None,
) -> dict[str, object]:
    if not JOB_TYPE_RE.fullmatch(type):
        raise ValueError(f"任务类型格式不对（应为 <领域>.<动作>）: {type!r}")
    if run_after is not None and run_after.tzinfo is None:
        raise ValueError("run_after 必须带时区")
    return {
        "type": type,
        "payload": dumps_json(dict(payload)),
        "run_after": run_after,
        "priority": priority,
        "max_attempts": max_attempts,
        "dedupe_key": dedupe_key,
    }


async def _enqueue(
    session: AsyncSession, params: dict[str, object], *, defer_on_conflict: bool = False
) -> int | None:
    if params["dedupe_key"] is None:
        statement = _INSERT_JOB
    elif defer_on_conflict:
        statement = _INSERT_JOB_DEDUPE_DEFER
    else:
        statement = _INSERT_JOB_DEDUPE
    job_id = (await session.execute(statement, params)).scalar_one_or_none()
    return None if job_id is None else int(job_id)


class SqlJobQueue:
    """实现各领域 app 里的 ``JobQueue`` 端口；绑定在 UoW 的 session 上，与业务数据同一事务。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        type: str,
        payload: Mapping[str, object],
        *,
        run_after: datetime | None = None,
        dedupe_key: str | None = None,
        priority: int = 0,
        max_attempts: int | None = None,
        defer_on_conflict: bool = False,
    ) -> int | None:
        """入队，返回任务 ID；去重键冲突（已有同类任务在排队或执行）时返回 None。

        ``defer_on_conflict=True`` 时若已有排队中的同类去重任务，将其 ``run_after`` 顺延到较晚的时间。
        ``payload`` 只放 ID 和少量参数（键用 snake_case），不放正文。
        """
        params = _enqueue_params(type, payload, run_after, dedupe_key, priority, max_attempts)
        return await _enqueue(self._session, params, defer_on_conflict=defer_on_conflict)


class JobQueueWriter:
    """自带事务的入队器：每次 ``enqueue`` 单独提交，给没有业务事务的场景用（如命令行）。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def enqueue(
        self,
        type: str,
        payload: Mapping[str, object],
        *,
        run_after: datetime | None = None,
        dedupe_key: str | None = None,
        priority: int = 0,
        max_attempts: int | None = None,
        defer_on_conflict: bool = False,
    ) -> int | None:
        """入队并立即提交；参数同 ``SqlJobQueue.enqueue``。"""
        params = _enqueue_params(type, payload, run_after, dedupe_key, priority, max_attempts)
        async with self._session_factory() as session, session.begin():
            return await _enqueue(session, params, defer_on_conflict=defer_on_conflict)


# ---------------------------------------------------------------------------
# 认领与结果（worker 用）、管理（命令行和系统状态用）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClaimedJob:
    """已认领、等待执行的任务。``attempts`` 已包含本次。"""

    id: int
    type: str
    payload: Mapping[str, JsonValue]
    attempts: int
    max_attempts: int


@dataclass(frozen=True)
class JobInfo:
    """命令行展示用的任务信息。"""

    id: int
    type: str
    status: str
    attempts: int
    max_attempts: int
    run_after: datetime
    created_at: datetime
    finished_at: datetime | None
    locked_by: str | None
    last_error: str | None


_CLAIM_ONE = text(
    "UPDATE jobs SET status = 'running', locked_at = :now, locked_by = :worker_id, "
    "attempts = attempts + 1, updated_at = :now "
    "WHERE id = ("
    "  SELECT id FROM jobs"
    "  WHERE status = 'queued' AND run_after <= :now AND type = ANY(:types)"
    "  ORDER BY priority DESC, run_after, id"
    "  LIMIT 1"
    "  FOR UPDATE SKIP LOCKED"
    ") "
    "RETURNING id, type, payload, attempts, max_attempts"
)
# 结果写回时用 (locked_by, attempts) 作防护：任务被当作卡死回收、又被重新认领后，旧的执行不能覆盖它。
_MARK_SUCCEEDED = text(
    "UPDATE jobs SET status = 'succeeded', finished_at = :now, updated_at = :now "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker_id AND attempts = :attempts "
    "RETURNING id"
)
_MARK_RETRY = text(
    "UPDATE jobs SET status = 'queued', run_after = :run_after, locked_at = NULL, locked_by = NULL, "
    "attempts = attempts - :refund, last_error = COALESCE(:error, last_error), updated_at = :now "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker_id AND attempts = :attempts "
    "RETURNING id"
)
_MARK_FAILED = text(
    "UPDATE jobs SET status = 'failed', last_error = :error, finished_at = :now, updated_at = :now "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker_id AND attempts = :attempts "
    "RETURNING id"
)
_RELEASE = text(
    "UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL, "
    "attempts = attempts - 1, updated_at = :now "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker_id AND attempts = :attempts "
    "RETURNING id"
)
_RECLAIM_TYPE = text(
    "UPDATE jobs SET "
    "status = CASE WHEN attempts >= COALESCE(:max_attempts, max_attempts) "
    "  THEN 'failed' ELSE 'queued' END, "
    "finished_at = CASE WHEN attempts >= COALESCE(:max_attempts, max_attempts) "
    "  THEN CAST(:now AS timestamptz) END, "
    "locked_at = NULL, locked_by = NULL, last_error = '执行超时，被回收', updated_at = :now "
    "WHERE status = 'running' AND locked_at < :cutoff AND type = :type "
    "RETURNING id"
)
_RECLAIM_OTHERS = text(
    "UPDATE jobs SET "
    "status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END, "
    "finished_at = CASE WHEN attempts >= max_attempts THEN CAST(:now AS timestamptz) END, "
    "locked_at = NULL, locked_by = NULL, last_error = '执行超时，被回收', updated_at = :now "
    "WHERE status = 'running' AND locked_at < :cutoff AND NOT (type = ANY(:types)) "
    "RETURNING id"
)
_RECOVER_ORPHANS = text(
    "UPDATE jobs SET "
    "status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END, "
    "finished_at = CASE WHEN attempts >= max_attempts THEN CAST(:now AS timestamptz) END, "
    "locked_at = NULL, locked_by = NULL, updated_at = :now, "
    "last_error = COALESCE(last_error, 'worker 异常退出，任务被回收') "
    "WHERE status = 'running' AND (locked_by IS NULL OR NOT EXISTS ("
    "  SELECT 1 FROM pg_locks l"
    "  WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 2"
    "    AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    "    AND l.classid::bigint = :ns"
    "    AND l.objid::bigint = (hashtext(jobs.locked_by)::bigint & 4294967295)"
    ")) "
    "RETURNING id"
)
_LIST_JOBS = text(
    "SELECT id, type, status, attempts, max_attempts, run_after, created_at, "
    "finished_at, locked_by, last_error FROM jobs "
    "WHERE (CAST(:status AS text) IS NULL OR status = :status) "
    "AND (CAST(:type AS text) IS NULL OR type = :type) "
    "ORDER BY id DESC LIMIT :limit"
)


class JobStore:
    """任务表的认领、结果写回和管理操作；每个方法自带短事务。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        """所用的 session 工厂。"""
        return self._session_factory

    # -- worker ---------------------------------------------------------------

    async def claim(
        self, worker_id: str, free_by_type: Mapping[str, int], total: int, now: datetime
    ) -> list[ClaimedJob]:
        """认领最多 ``total`` 个已到期任务，每种类型不超过 ``free_by_type`` 里的空槽数。"""
        free = {t: n for t, n in free_by_type.items() if n > 0}
        claimed: list[ClaimedJob] = []
        async with self._session_factory() as session, session.begin():
            while free and len(claimed) < total:
                row = (
                    await session.execute(
                        _CLAIM_ONE, {"now": now, "worker_id": worker_id, "types": list(free)}
                    )
                ).one_or_none()
                if row is None:
                    break
                job = ClaimedJob(
                    id=int(row.id),
                    type=str(row.type),
                    payload=dict(row.payload or {}),
                    attempts=int(row.attempts),
                    max_attempts=int(row.max_attempts),
                )
                claimed.append(job)
                free[job.type] -= 1
                if free[job.type] <= 0:
                    del free[job.type]
        return claimed

    async def _fenced_update(
        self, statement: TextClause, job: ClaimedJob, worker_id: str, **params: object
    ) -> bool:
        async with self._session_factory() as session, session.begin():
            result = await session.execute(
                statement,
                {"id": job.id, "worker_id": worker_id, "attempts": job.attempts, **params},
            )
            return result.one_or_none() is not None

    async def mark_succeeded(self, job: ClaimedJob, worker_id: str, now: datetime) -> bool:
        """任务成功。"""
        return await self._fenced_update(_MARK_SUCCEEDED, job, worker_id, now=now)

    async def mark_retry(
        self,
        job: ClaimedJob,
        worker_id: str,
        *,
        run_after: datetime,
        error: str | None,
        refund_attempt: bool,
        now: datetime,
    ) -> bool:
        """任务回到排队，``run_after`` 之后再执行；``refund_attempt`` 时这次不计入执行次数。"""
        return await self._fenced_update(
            _MARK_RETRY,
            job,
            worker_id,
            run_after=run_after,
            refund=1 if refund_attempt else 0,
            error=error,
            now=now,
        )

    async def mark_failed(
        self, job: ClaimedJob, worker_id: str, *, error: str, now: datetime
    ) -> bool:
        """任务最终失败。"""
        return await self._fenced_update(_MARK_FAILED, job, worker_id, error=error, now=now)

    async def release(self, job: ClaimedJob, worker_id: str, now: datetime) -> bool:
        """优雅退出时把未完成的任务放回排队，这次不算执行（``attempts - 1``）。"""
        return await self._fenced_update(_RELEASE, job, worker_id, now=now)

    async def fail_unknown_types(
        self, registered: Sequence[str], now: datetime
    ) -> list[tuple[int, str]]:
        """已到期、但没有登记处理器的任务直接标为失败。"""
        async with self._session_factory() as session, session.begin():
            rows = await session.execute(
                text(
                    "UPDATE jobs SET status = 'failed', finished_at = :now, updated_at = :now, "
                    "last_error = '没有处理器: ' || type "
                    "WHERE status = 'queued' AND run_after <= :now AND NOT (type = ANY(:types)) "
                    "RETURNING id, type"
                ),
                {"now": now, "types": list(registered)},
            )
            return [(int(r.id), str(r.type)) for r in rows]

    async def reclaim_stuck(
        self,
        timeouts: Mapping[str, timedelta],
        max_attempts: Mapping[str, int | None],
        now: datetime,
        *,
        default_timeout: timedelta = DEFAULT_TIMEOUT,
    ) -> int:
        """回收卡死的任务：执行中超过「类型超时 + 1 分钟」仍未结束的，改回排队（次数用完则失败）。"""
        ids: list[int] = []
        async with self._session_factory() as session, session.begin():
            for job_type, timeout in timeouts.items():
                result = await session.execute(
                    _RECLAIM_TYPE,
                    {
                        "now": now,
                        "cutoff": now - timeout - STUCK_GRACE,
                        "type": job_type,
                        "max_attempts": max_attempts.get(job_type),
                    },
                )
                ids.extend(int(r.id) for r in result)
            result = await session.execute(
                _RECLAIM_OTHERS,
                {
                    "now": now,
                    "cutoff": now - default_timeout - STUCK_GRACE,
                    "types": list(timeouts),
                },
            )
            ids.extend(int(r.id) for r in result)
        if ids:
            logger.warning("回收卡死的任务 %s", ids)
        return len(ids)

    async def next_run_after(
        self, claimable: Sequence[str], registered: Sequence[str]
    ) -> datetime | None:
        """下一个需要处理的排队任务时间：可认领类型的任务，以及没有处理器的任务（要标失败）。"""
        async with self._session_factory() as session:
            value = (
                await session.execute(
                    text(
                        "SELECT min(run_after) FROM jobs WHERE status = 'queued' "
                        "AND (type = ANY(:claimable) OR NOT (type = ANY(:registered)))"
                    ),
                    {"claimable": list(claimable), "registered": list(registered)},
                )
            ).scalar_one_or_none()
        return value if isinstance(value, datetime) else None

    async def next_stuck_deadline(
        self, timeouts: Mapping[str, timedelta], *, default_timeout: timedelta = DEFAULT_TIMEOUT
    ) -> datetime | None:
        """最早会被判定为卡死的时间点。"""
        async with self._session_factory() as session:
            rows = await session.execute(
                text(
                    "SELECT type, min(locked_at) AS locked_at FROM jobs "
                    "WHERE status = 'running' AND locked_at IS NOT NULL GROUP BY type"
                )
            )
            deadlines = [
                r.locked_at + timeouts.get(str(r.type), default_timeout) + STUCK_GRACE for r in rows
            ]
        return min(deadlines, default=None)

    async def recover_orphans(self, now: datetime) -> list[int]:
        """回收不属于任何在线 worker 的执行中任务（改回排队；次数用完则失败）。

        在线 worker 在自己的 LISTEN 连接上持有以 worker ID 为键的会话级 advisory lock，
        连接断开锁就自动释放，所以 ``pg_locks`` 里查不到锁的 ``locked_by`` 就是已经不在的 worker。
        """
        async with self._session_factory() as session, session.begin():
            rows = await session.execute(
                _RECOVER_ORPHANS, {"now": now, "ns": WORKER_LOCK_NAMESPACE}
            )
            return [int(r.id) for r in rows]

    # -- 管理 -----------------------------------------------------------------

    async def list_jobs(
        self, *, status: str | None = None, type: str | None = None, limit: int = 20
    ) -> list[JobInfo]:
        """按 ID 倒序列出任务。"""
        async with self._session_factory() as session:
            rows = await session.execute(
                _LIST_JOBS, {"status": status, "type": type, "limit": limit}
            )
            return [
                JobInfo(
                    id=int(r.id),
                    type=str(r.type),
                    status=str(r.status),
                    attempts=int(r.attempts),
                    max_attempts=int(r.max_attempts),
                    run_after=r.run_after,
                    created_at=r.created_at,
                    finished_at=r.finished_at,
                    locked_by=r.locked_by,
                    last_error=r.last_error,
                )
                for r in rows
            ]

    async def retry(self, job_id: int) -> bool:
        """失败的任务重新排队（attempts 清零）。

        Raises:
            JobConflictError: 已有同类型、同去重键的任务在排队或执行。
        """
        try:
            async with self._session_factory() as session, session.begin():
                result = await session.execute(
                    text(
                        "UPDATE jobs SET status = 'queued', attempts = 0, run_after = now(), "
                        "locked_at = NULL, locked_by = NULL, finished_at = NULL, updated_at = now() "
                        "WHERE id = :id AND status = 'failed' RETURNING id"
                    ),
                    {"id": job_id},
                )
                return result.one_or_none() is not None
        except IntegrityError as err:
            raise JobConflictError(f"任务 {job_id} 已有同类任务在排队或执行") from err

    async def failed_ids(self) -> list[int]:
        """全部失败任务的 ID。"""
        async with self._session_factory() as session:
            rows = await session.execute(
                text("SELECT id FROM jobs WHERE status = 'failed' ORDER BY id")
            )
            return [int(r.id) for r in rows]

    async def cancel(self, job_id: int) -> bool:
        """取消排队中的任务。"""
        async with self._session_factory() as session, session.begin():
            result = await session.execute(
                text(
                    "UPDATE jobs SET status = 'cancelled', finished_at = now(), updated_at = now() "
                    "WHERE id = :id AND status = 'queued' RETURNING id"
                ),
                {"id": job_id},
            )
            return result.one_or_none() is not None

    async def counts(self) -> dict[str, int]:
        """各状态的任务数。"""
        async with self._session_factory() as session:
            rows = await session.execute(
                text("SELECT status, count(*) AS n FROM jobs GROUP BY status")
            )
            found = {str(r.status): int(r.n) for r in rows}
        return {status: found.get(status, 0) for status in JOB_STATUSES}

    async def oldest_queued_age(self, now: datetime) -> float:
        """最早一个已到期排队任务等了多少秒；没有时为 0。"""
        async with self._session_factory() as session:
            oldest = (
                await session.execute(
                    text(
                        "SELECT min(run_after) FROM jobs WHERE status = 'queued' AND run_after <= :now"
                    ),
                    {"now": now},
                )
            ).scalar_one_or_none()
        if not isinstance(oldest, datetime):
            return 0.0
        return max((now - oldest).total_seconds(), 0.0)


class JobConflictError(Exception):
    """重新排队时与已有的同类任务冲突（去重键）。"""
