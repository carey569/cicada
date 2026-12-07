"""删除并重建一个 PostgreSQL 数据库（只用于本地端到端测试）。

用法：``uv run python scripts/reset_database.py postgresql+asyncpg://user:pass@host:port/dbname``
"""

import asyncio
import sys

import asyncpg
from sqlalchemy.engine import make_url

from cicada.platform.config import to_asyncpg_dsn


async def reset(url: str) -> None:
    """连到同一服务器的 ``postgres`` 库，删除并重建目标库。"""
    sa_url = make_url(url)
    name = sa_url.database
    if not name or not name.startswith(("cicada_e2e", "cicada_test")):
        raise SystemExit(f"拒绝重建 {name!r}：只允许 cicada_e2e* 或 cicada_test* 开头的库")
    admin = to_asyncpg_dsn(sa_url.set(database="postgres").render_as_string(hide_password=False))
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(reset(sys.argv[1]))
