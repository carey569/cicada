"""db 与 crypto 适配器（真实 PostgreSQL、真实 argon2）。"""

from datetime import timedelta

from argon2 import PasswordHasher as Argon2
from sqlalchemy import text

from cicada.identity.adapters.crypto.argon2_hasher import Argon2PasswordHasher
from cicada.identity.adapters.db.credential_store import (
    JWT_SECRET_KEY,
    SESSION_EPOCH_KEY,
    SqlSessionEpochReader,
    load_jwt_secret,
)
from cicada.identity.adapters.db.uow import IdentityUnitOfWork
from cicada.identity.domain.model import Credential
from cicada.platform.db import Database
from cicada.platform.settings_store import SettingsStore
from tests.fakes import FakeClock
from tests.identity.support import fast_argon2

IP = "203.0.113.7"
OTHER_IP = "2001:db8::1"


async def test_credential_store_round_trip(database: Database) -> None:
    async with IdentityUnitOfWork(database.session_factory) as uow:
        assert await uow.credentials.load() == Credential(None, 0)
        await uow.credentials.save(Credential("hash-1", 3))
        await uow.events.append("identity.password.changed", "credential", "owner", {})
        await uow.commit()
    async with IdentityUnitOfWork(database.session_factory) as uow:
        assert await uow.credentials.load() == Credential("hash-1", 3)
    assert await SqlSessionEpochReader(database.session_factory).current_epoch() == 3


async def test_uncommitted_changes_roll_back(database: Database) -> None:
    async with IdentityUnitOfWork(database.session_factory) as uow:
        await uow.credentials.save(Credential("hash-1", 9))
    assert await SqlSessionEpochReader(database.session_factory).current_epoch() == 0


async def test_bad_epoch_value_reads_as_zero(database: Database) -> None:
    await SettingsStore(database.session_factory).set(SESSION_EPOCH_KEY, "oops")
    assert await SqlSessionEpochReader(database.session_factory).current_epoch() == 0


async def test_attempt_stats(database: Database, fake_clock: FakeClock) -> None:
    now = fake_clock.now()
    async with IdentityUnitOfWork(database.session_factory) as uow:
        repo = uow.attempts
        # 两小时前的失败不算；成功之前的失败不算
        await repo.record(IP, "ua", succeeded=False, at=now - timedelta(hours=2))
        await repo.record(IP, "ua", succeeded=False, at=now - timedelta(minutes=30))
        await repo.record(IP, "ua", succeeded=True, at=now - timedelta(minutes=20))
        await repo.record(IP, "ua", succeeded=False, at=now - timedelta(minutes=10))
        await repo.record(IP, "ua", succeeded=False, at=now - timedelta(seconds=40))
        await repo.record(IP, None, succeeded=False, at=now - timedelta(seconds=10))
        await repo.record(OTHER_IP, "x" * 2000, succeeded=False, at=now - timedelta(seconds=5))
        await uow.commit()
    async with IdentityUnitOfWork(database.session_factory) as uow:
        stats = await uow.attempts.stats(IP, now)
        other = await uow.attempts.stats(OTHER_IP, now)
    assert stats.ip_failures_1m == 2
    assert stats.ip_oldest_failure_1m == now - timedelta(seconds=40)
    assert stats.ip_failures_1h == 3
    assert stats.ip_last_failure_at == now - timedelta(seconds=10)
    assert stats.global_failures_1h == 5  # 全局不看成功登录
    assert other.ip_failures_1m == 1
    async with database.transaction() as session:
        ua_len = (
            await session.execute(
                text("SELECT length(user_agent) FROM login_attempts WHERE client_ip = :ip"),
                {"ip": OTHER_IP},
            )
        ).scalar_one()
    assert ua_len == 512


async def test_purge_before(database: Database, fake_clock: FakeClock) -> None:
    now = fake_clock.now()
    async with IdentityUnitOfWork(database.session_factory) as uow:
        await uow.attempts.record(IP, None, succeeded=False, at=now - timedelta(days=91))
        await uow.attempts.record(IP, None, succeeded=True, at=now - timedelta(days=1))
        assert await uow.attempts.purge_before(now - timedelta(days=90)) == 1
        await uow.commit()
    async with IdentityUnitOfWork(database.session_factory) as uow:
        assert (await uow.attempts.stats(IP, now)).ip_failures_1h == 0


async def test_jwt_secret_generated_once(database: Database) -> None:
    store = SettingsStore(database.session_factory)
    first = await load_jwt_secret(store, None)
    assert len(first) >= 43
    assert await load_jwt_secret(store, None) == first
    assert await store.get(JWT_SECRET_KEY) == first
    assert await load_jwt_secret(store, "env-secret-" + "x" * 32) == "env-secret-" + "x" * 32


async def test_argon2_hasher() -> None:
    hasher = fast_argon2()
    hashed = await hasher.hash("correct horse battery staple")
    assert hashed.startswith("$argon2id$")
    assert await hasher.verify(hashed, "correct horse battery staple")
    assert not await hasher.verify(hashed, "wrong")
    assert not await hasher.verify("not-a-hash", "wrong")
    # 测试用的低成本参数与库默认参数不同：默认哈希器认为需要重新哈希
    assert Argon2PasswordHasher(Argon2()).needs_rehash(hashed)
    assert not hasher.needs_rehash(hashed)
