"""事件日志（只追加）与「事件 → 任务」同事务触发。

各领域在自己的 ``app/ports.py`` 里定义只有一个 ``append`` 方法的 ``EventLog`` 端口：

    class EventLog(Protocol):
        async def append(self, type: str, subject_type: str, subject_id: str,
                         data: Mapping[str, object] | None = None) -> None: ...

用例里优先用 UnitOfWork 上的 ``uow.events``（``SqlEventLog``，与业务数据同一事务）；
没有业务事务的场景用 ``EventLogWriter``（自带事务）。

模块可以通过 ``DomainModule.event_triggers`` 登记「事件 → 任务」规则：当某个事件写入 ``events`` 时，
在同一事务里把对应任务入队（支持延迟与去重顺延，例如会话空闲 10 分钟后抽取记忆）。
"""

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.clock import Clock, SystemClock
from cicada.platform.jobs import SqlJobQueue
from cicada.platform.jsonvalue import dumps_json
from cicada.platform.logging import current_request_id

logger = logging.getLogger(__name__)

EVENT_TYPE_RE = re.compile(r"^[a-z]+\.[a-z_]+\.[a-z_]+$")
"""``<领域>.<对象>.<动作过去式>``，全小写。"""

MAX_EVENT_DATA_BYTES = 8 * 1024

_INSERT_EVENT = text(
    "INSERT INTO events (type, subject_type, subject_id, data, request_id) "
    "VALUES (:type, :subject_type, :subject_id, CAST(:data AS jsonb), :request_id)"
)


class InvalidEventError(ValueError):
    """事件类型格式不对、data 不能序列化或超过 8 KB。"""


type EventPayloadBuilder = Callable[[str, str, Mapping[str, object]], Mapping[str, object] | None]
type EventDedupeBuilder = Callable[[str, str, Mapping[str, object]], str | None]


@dataclass(frozen=True)
class EventJobTrigger:
    """一条「事件 → 任务」触发规则。

    Attributes:
        event_type: 监听的事件类型，如 ``records.record.processed``。
        job_type: 触发的任务类型，如 ``memory.extract_record``。
        payload_builder: ``(subject_type, subject_id, data) -> payload | None``；返回 None 时不入队。
        dedupe_key_builder: 可选去重键构造器。
        delay: 延迟多久执行；None 表示立即。
        defer_on_conflict: 去重键冲突且原任务仍在排队时，是否将执行时间顺延到 ``now + delay``。
        priority: 任务优先级。
    """

    event_type: str
    job_type: str
    payload_builder: EventPayloadBuilder
    dedupe_key_builder: EventDedupeBuilder | None = None
    delay: timedelta | None = None
    defer_on_conflict: bool = False
    priority: int = 0


class EventTriggerRegistry:
    """事件类型 → 触发规则列表。"""

    def __init__(self, triggers: Iterable[EventJobTrigger] = ()) -> None:
        self._by_event: dict[str, list[EventJobTrigger]] = {}
        self.register_all(triggers)

    def register(self, trigger: EventJobTrigger) -> None:
        """登记一条触发规则。"""
        self._by_event.setdefault(trigger.event_type, []).append(trigger)

    def register_all(self, triggers: Iterable[EventJobTrigger]) -> None:
        """批量登记。"""
        for trigger in triggers:
            self.register(trigger)

    def for_event(self, event_type: str) -> tuple[EventJobTrigger, ...]:
        """取匹配某个事件类型的全部触发规则。"""
        return tuple(self._by_event.get(event_type, ()))


def _event_params(
    type: str, subject_type: str, subject_id: str, data: Mapping[str, object] | None
) -> dict[str, object]:
    if not EVENT_TYPE_RE.fullmatch(type):
        raise InvalidEventError(f"事件类型格式不对: {type!r}")
    if not subject_type or not subject_id:
        raise InvalidEventError("subject_type 和 subject_id 不能为空")
    try:
        encoded = dumps_json(dict(data or {}))
    except ValueError as err:
        raise InvalidEventError(f"事件 {type} 的 data 不能序列化: {err}") from err
    if len(encoded.encode()) > MAX_EVENT_DATA_BYTES:
        raise InvalidEventError(f"事件 {type} 的 data 超过 8 KB")
    return {
        "type": type,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "data": encoded,
        "request_id": current_request_id(),
    }


async def _dispatch_triggers(
    session: AsyncSession,
    triggers: EventTriggerRegistry | None,
    clock: Clock | None,
    *,
    event_type: str,
    subject_type: str,
    subject_id: str,
    data: Mapping[str, object],
) -> None:
    if triggers is None:
        return
    matched = triggers.for_event(event_type)
    if not matched:
        return
    queue = SqlJobQueue(session)
    clk = clock or SystemClock()
    for trigger in matched:
        payload = trigger.payload_builder(subject_type, subject_id, data)
        if payload is None:
            continue
        dedupe_key = (
            trigger.dedupe_key_builder(subject_type, subject_id, data)
            if trigger.dedupe_key_builder is not None
            else None
        )
        run_after = clk.now() + trigger.delay if trigger.delay is not None else None
        await queue.enqueue(
            trigger.job_type,
            payload,
            run_after=run_after,
            dedupe_key=dedupe_key,
            priority=trigger.priority,
            defer_on_conflict=trigger.defer_on_conflict,
        )


class SqlEventLog:
    """绑定在 UoW 的 session 上，与业务数据同一事务；``request_id`` 自动取当前日志上下文。"""

    def __init__(
        self,
        session: AsyncSession,
        *,
        triggers: EventTriggerRegistry | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._session = session
        self._triggers = triggers
        self._clock = clock

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件，并在同一事务里入队匹配的触发任务。

        Raises:
            InvalidEventError: 类型格式不对、data 不能序列化或超过 8 KB（写之前校验，不会弄坏事务）。
        """
        payload = dict(data or {})
        params = _event_params(type, subject_type, subject_id, payload)
        await self._session.execute(_INSERT_EVENT, params)
        await _dispatch_triggers(
            self._session,
            self._triggers,
            self._clock,
            event_type=type,
            subject_type=subject_type,
            subject_id=subject_id,
            data=payload,
        )


class EventLogWriter:
    """自带事务的事件写入器：每次 ``append`` 单独提交，给没有业务事务的场景用。"""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        triggers: EventTriggerRegistry | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._triggers = triggers
        self._clock = clock

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件并在同一事务里入队匹配的触发任务后立即提交。"""
        payload = dict(data or {})
        params = _event_params(type, subject_type, subject_id, payload)
        async with self._session_factory() as session, session.begin():
            await session.execute(_INSERT_EVENT, params)
            await _dispatch_triggers(
                session,
                self._triggers,
                self._clock,
                event_type=type,
                subject_type=subject_type,
                subject_id=subject_id,
                data=payload,
            )
