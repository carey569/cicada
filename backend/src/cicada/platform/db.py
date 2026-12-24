"""数据库：engine 与 session、ORM 基类、async UnitOfWork 基类。

所有领域的 ORM 模型都继承同一个 ``Base``，约束命名规则统一，Alembic 生成的约束名稳定。
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Self
from weakref import WeakKeyDictionary

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from cicada.platform.clock import Clock
from cicada.platform.events import EventTriggerRegistry, SqlEventLog
from cicada.platform.jobs import SqlJobQueue

_SESSION_EVENT_TRIGGERS: WeakKeyDictionary[
    async_sessionmaker[AsyncSession], tuple[EventTriggerRegistry, Clock]
] = WeakKeyDictionary()


def bind_event_triggers(
    session_factory: async_sessionmaker[AsyncSession],
    triggers: EventTriggerRegistry,
    clock: Clock,
) -> None:
    """把事件触发器注册表绑定到某个 session_factory，供所有 UoW 的 ``uow.events`` 自动使用。"""
    _SESSION_EVENT_TRIGGERS[session_factory] = (triggers, clock)


NAMING_CONVENTION = {
    "ix": "%(table_name)s_%(column_0_N_name)s_idx",
    "uq": "%(table_name)s_%(column_0_N_name)s_key",
    "ck": "%(table_name)s_%(constraint_name)s_check",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "pk": "%(table_name)s_pkey",
}


class Base(DeclarativeBase):
    """全部 ORM 模型的基类。"""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Database:
    """一个进程一个：持有 async engine 和 session 工厂。"""

    def __init__(
        self,
        url: str,
        *,
        pool_size: int = 5,
        max_overflow: int = 5,
        statement_timeout_ms: int = 30_000,
        application_name: str = "cicada",
    ) -> None:
        self.url = url
        self.application_name = application_name
        self.engine: AsyncEngine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=True,
            connect_args={
                "server_settings": {
                    "application_name": application_name,
                    "statement_timeout": str(statement_timeout_ms),
                    "timezone": "UTC",
                }
            },
        )
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine, expire_on_commit=False
        )

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """开一个事务：正常退出时提交，出错时回滚。"""
        async with self.session_factory() as session, session.begin():
            yield session

    async def dispose(self) -> None:
        """关闭连接池。"""
        await self.engine.dispose()


class SqlAlchemyUnitOfWork:
    """一次用例对应一个事务；退出上下文时未提交的修改全部回滚。

    各领域在自己的 ``adapters/db`` 里继承，在 ``_bind_repositories`` 里挂上本领域的仓储。
    ``events``、``jobs`` 与仓储共用同一个 session：事件、入队和业务数据同一个事务。
    """

    session: AsyncSession
    events: SqlEventLog
    jobs: SqlJobQueue

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __aenter__(self) -> Self:
        """开始事务并创建仓储。"""
        self.session = self._session_factory()
        binding = _SESSION_EVENT_TRIGGERS.get(self._session_factory)
        triggers, clock = binding if binding is not None else (None, None)
        self.events = SqlEventLog(self.session, triggers=triggers, clock=clock)
        self.jobs = SqlJobQueue(self.session)
        self._bind_repositories(self.session)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """回滚未提交的修改（已提交时是空操作）并关闭 session。"""
        try:
            await self.session.rollback()
        finally:
            await self.session.close()

    async def commit(self) -> None:
        """提交事务。"""
        await self.session.commit()

    async def rollback(self) -> None:
        """显式回滚。"""
        await self.session.rollback()

    def _bind_repositories(self, session: AsyncSession) -> None:
        """子类在这里创建本领域的仓储。"""
