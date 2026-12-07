"""事件日志（只追加）。

各领域在自己的 ``app/ports.py`` 里定义只有一个 ``append`` 方法的 ``EventLog`` 端口：

    class EventLog(Protocol):
        async def append(self, type: str, subject_type: str, subject_id: str,
                         data: Mapping[str, object] | None = None) -> None: ...

用例里优先用 UnitOfWork 上的 ``uow.events``（``SqlEventLog``，与业务数据同一事务）；
没有业务事务的场景用 ``EventLogWriter``（自带事务）。
"""

import re
from collections.abc import Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.jsonvalue import dumps_json
from cicada.platform.logging import current_request_id

EVENT_TYPE_RE = re.compile(r"^[a-z]+\.[a-z_]+\.[a-z_]+$")
"""``<领域>.<对象>.<动作过去式>``，全小写。"""

MAX_EVENT_DATA_BYTES = 8 * 1024

_INSERT_EVENT = text(
    "INSERT INTO events (type, subject_type, subject_id, data, request_id) "
    "VALUES (:type, :subject_type, :subject_id, CAST(:data AS jsonb), :request_id)"
)


class InvalidEventError(ValueError):
    """事件类型格式不对、data 不能序列化或超过 8 KB。"""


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


class SqlEventLog:
    """绑定在 UoW 的 session 上，与业务数据同一事务；``request_id`` 自动取当前日志上下文。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件。

        Raises:
            InvalidEventError: 类型格式不对、data 不能序列化或超过 8 KB（写之前校验，不会弄坏事务）。
        """
        params = _event_params(type, subject_type, subject_id, data)
        await self._session.execute(_INSERT_EVENT, params)


class EventLogWriter:
    """自带事务的事件写入器：每次 ``append`` 单独提交，给没有业务事务的场景用。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件并立即提交。"""
        params = _event_params(type, subject_type, subject_id, data)
        async with self._session_factory() as session, session.begin():
            await session.execute(_INSERT_EVENT, params)
