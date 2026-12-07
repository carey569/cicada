"""各领域测试共用的替身：假时钟、内存版事件日志 / 任务队列 / UnitOfWork。

用例测试（domain、app 层）用它们，不需要数据库；继承 ``InMemoryUnitOfWork`` 挂上本领域的内存版仓储。
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Self


class FakeClock:
    """固定时间的时钟，测试里手动拨动。``now()`` 返回带时区的时间。"""

    def __init__(self, now: datetime) -> None:
        if now.tzinfo is None:
            raise ValueError("FakeClock 需要带时区的时间")
        self._now = now

    def now(self) -> datetime:
        """当前（假的）时间。"""
        return self._now

    def set(self, now: datetime) -> None:
        """把时间设到指定时刻。"""
        self._now = now

    def advance(self, delta: timedelta) -> None:
        """往后拨。"""
        self._now += delta


@dataclass(frozen=True)
class RecordedEvent:
    """内存版事件日志记下的一条事件。"""

    type: str
    subject_type: str
    subject_id: str
    data: Mapping[str, object]


class InMemoryEventLog:
    """实现各领域的 ``EventLog`` 端口。"""

    def __init__(self) -> None:
        self.events: list[RecordedEvent] = []

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """记下事件。"""
        self.events.append(RecordedEvent(type, subject_type, subject_id, dict(data or {})))


@dataclass(frozen=True)
class RecordedJob:
    """内存版任务队列记下的一个任务。"""

    id: int
    type: str
    payload: Mapping[str, object]
    run_after: datetime | None = None
    dedupe_key: str | None = None
    priority: int = 0
    max_attempts: int | None = None


@dataclass
class InMemoryJobQueue:
    """实现各领域的 ``JobQueue`` 端口；去重键语义与真实队列一致（同类型同键只排一个）。"""

    jobs: list[RecordedJob] = field(default_factory=list)

    async def enqueue(
        self,
        type: str,
        payload: Mapping[str, object],
        *,
        run_after: datetime | None = None,
        dedupe_key: str | None = None,
        priority: int = 0,
        max_attempts: int | None = None,
    ) -> int | None:
        """记下任务；去重键冲突时返回 None。"""
        if dedupe_key is not None and any(
            j.type == type and j.dedupe_key == dedupe_key for j in self.jobs
        ):
            return None
        job = RecordedJob(
            len(self.jobs) + 1, type, dict(payload), run_after, dedupe_key, priority, max_attempts
        )
        self.jobs.append(job)
        return job.id


class InMemoryUnitOfWork:
    """各领域在测试里继承它，挂上内存版仓储。

    ``events``、``jobs`` 在提交时才对外可见：未提交退出时丢弃本次写入，模拟事务回滚。
    """

    def __init__(self) -> None:
        self.events = InMemoryEventLog()
        self.jobs = InMemoryJobQueue()
        self.committed = False
        self.commits = 0
        self._snapshot: tuple[int, int] = (0, 0)

    async def __aenter__(self) -> Self:
        """开始一次「事务」。"""
        self.committed = False
        self._snapshot = (len(self.events.events), len(self.jobs.jobs))
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """未提交时丢弃本次写入的事件和任务。"""
        if not self.committed:
            del self.events.events[self._snapshot[0] :]
            del self.jobs.jobs[self._snapshot[1] :]

    async def commit(self) -> None:
        """提交。"""
        self.committed = True
        self.commits += 1

    async def rollback(self) -> None:
        """回滚。"""
        del self.events.events[self._snapshot[0] :]
        del self.jobs.jobs[self._snapshot[1] :]
