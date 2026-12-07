"""Alembic 迁移环境（async）。

- 数据库地址：程序调用时由 ``config.attributes["database_url"]`` 传入；命令行直接调用 alembic 时
  读取 ``CICADA_DATABASE_URL``（也读 ``backend/.env``）。
- ``target_metadata`` 是共用的 ``Base.metadata``：自动导入平台表和每个 ``*.db.models`` 模块
  （各领域的 ``cicada/<领域>/adapters/db/models.py``），新增领域不用改这个文件。
"""

import asyncio
import importlib
import pkgutil
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import cicada
import cicada.platform.tables  # 注册平台表
from cicada.platform.config import DatabaseSettings
from cicada.platform.db import Base

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)


def _import_all_models() -> None:
    """导入 cicada 包下所有 ``*.db.models`` 模块，让它们的表注册到 ``Base.metadata``。"""
    for info in pkgutil.walk_packages(cicada.__path__, prefix="cicada."):
        if info.name.endswith(".db.models"):
            importlib.import_module(info.name)


_import_all_models()
target_metadata = Base.metadata


def _database_url() -> str:
    url = config.attributes.get("database_url")
    if isinstance(url, str) and url:
        return url
    return DatabaseSettings().database_url  # type: ignore[call-arg]  # 从环境变量读取


def run_migrations_offline() -> None:
    """生成 SQL 而不连接数据库（``alembic upgrade --sql``）。"""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_do_run_migrations)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    """连接数据库执行迁移。"""
    asyncio.run(_run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
