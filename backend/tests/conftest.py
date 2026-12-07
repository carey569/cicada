"""测试基础设施（所有领域共用）。

环境变量：

- ``CICADA_TEST_DATABASE_URL``：测试库地址（库名必须含 ``test``）。会话开始时**删库重建**并执行迁移；
  未设置时，需要数据库的测试自动跳过。
- ``CICADA_TEST_MIGRATION_TARGETS``：逗号分隔的 revision（如 ``0001_platform,0001_records``）。
  设置时只升级到这些 revision（并行开发时互不影响），同时关闭启动时的迁移版本检查；不设置时 ``upgrade heads``。

fixture：

- ``database_url``（会话级）：建好、迁移好的测试库地址。
- ``settings``：指向测试库、数据目录在 ``tmp_path`` 下的 ``Settings``。
- ``database``：清空全部业务表后的 ``Database``（每个测试之间清空数据）。
- ``client_factory`` / ``client``：``httpx.AsyncClient`` + ``ASGITransport`` + lifespan 的测试客户端。
- ``fake_clock``：固定时间的假时钟（``tests.fakes.FakeClock``）。
"""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import asyncpg
import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import text
from sqlalchemy.engine import make_url

from cicada.main import create_app
from cicada.platform.config import Settings, to_asyncpg_dsn
from cicada.platform.db import Database
from cicada.platform.migrations import upgrade
from cicada.platform.modules import ModuleBuilder
from tests.fakes import FakeClock

TEST_DATABASE_URL_ENV = "CICADA_TEST_DATABASE_URL"
MIGRATION_TARGETS_ENV = "CICADA_TEST_MIGRATION_TARGETS"
TEST_PUBLIC_ORIGIN = "http://localhost:5173"
BACKEND_DIR = Path(__file__).resolve().parents[1]

# 测试里不做模型的后台启动检查（会发一次嵌入请求并写 llm_calls）。
os.environ.setdefault("CICADA_LLM_STARTUP_CHECK", "false")
# 命令行测试从环境变量读配置：统一用不需要密钥的 fake 模型配置。
os.environ.setdefault("CICADA_MODELS_CONFIG", str(BACKEND_DIR / "config" / "models.fake.yaml"))

type ClientFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


def migration_targets() -> list[str] | None:
    """``CICADA_TEST_MIGRATION_TARGETS`` 解析后的 revision 列表；未设置时为 None（升级 heads）。"""
    raw = os.environ.get(MIGRATION_TARGETS_ENV, "").strip()
    if not raw:
        return None
    return [part.strip() for part in raw.split(",") if part.strip()]


async def _recreate_database(url: str) -> None:
    sa_url = make_url(url)
    name = sa_url.database
    admin_dsn = to_asyncpg_dsn(
        sa_url.set(database="postgres").render_as_string(hide_password=False)
    )
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


def _prepare_database(url: str, targets: list[str] | None) -> None:
    asyncio.run(_recreate_database(url))
    upgrade(url, targets or ["heads"])


@pytest.fixture(scope="session")
def database_url() -> str:
    """删库重建测试库并执行迁移，返回地址。"""
    url = os.environ.get(TEST_DATABASE_URL_ENV, "").strip()
    if not url:
        pytest.skip(f"未设置 {TEST_DATABASE_URL_ENV}，跳过需要数据库的测试")
    name = make_url(url).database or ""
    if "test" not in name:
        pytest.exit(f"{TEST_DATABASE_URL_ENV} 的库名必须包含 test（会被删库重建）：{name}", 2)
    # 迁移的 env.py 用 asyncio.run，放到独立线程里，不影响 pytest-asyncio 的事件循环。
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(_prepare_database, url, migration_targets()).result()
    return url


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    """指向测试库的配置；数据目录在 tmp_path 下。"""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]  # pydantic-settings 的初始化参数
        database_url=database_url,
        public_origin=TEST_PUBLIC_ORIGIN,
        env="dev",
        data_dir=tmp_path / "data",
        log_format="console",
        schema_check=migration_targets() is None,
        models_config=BACKEND_DIR / "config" / "models.fake.yaml",
    )


async def truncate_all(database: Database) -> None:
    """清空除 ``alembic_version`` 外的全部表，并重置自增 ID。"""
    async with database.transaction() as session:
        rows = await session.execute(
            text(
                "SELECT quote_ident(tablename) AS name FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
            )
        )
        names = [str(r.name) for r in rows]
        if names:
            await session.execute(text(f"TRUNCATE {', '.join(names)} RESTART IDENTITY CASCADE"))


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    """清空数据后的测试库。"""
    db = Database(settings.database_url, application_name="cicada-test")
    await truncate_all(db)
    try:
        yield db
    finally:
        await db.dispose()


@asynccontextmanager
async def make_client(
    settings: Settings, builders: Sequence[ModuleBuilder] | None = None
) -> AsyncIterator[httpx.AsyncClient]:
    """创建应用（走 lifespan）并返回直连它的 httpx 客户端。"""
    app = create_app(settings, builders=builders)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


@pytest.fixture
def client_factory(settings: Settings, database: Database) -> ClientFactory:
    """``async with client_factory(builders=[...]) as client``；builders 为 None 时用全部已登记模块。"""

    def factory(
        builders: Sequence[ModuleBuilder] | None = None,
        *,
        settings_override: Settings | None = None,
    ) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        return make_client(settings_override or settings, builders)

    return factory


@pytest.fixture
async def client(client_factory: ClientFactory) -> AsyncIterator[httpx.AsyncClient]:
    """装配了 ``cicada.modules.MODULE_BUILDERS`` 全部模块的测试客户端。"""
    async with client_factory() as c:
        yield c


@pytest.fixture
def fake_clock() -> FakeClock:
    """固定在 2026-12-07 10:00（北京时间）的假时钟。"""
    return FakeClock(datetime(2026, 12, 7, 2, 0, tzinfo=UTC))
