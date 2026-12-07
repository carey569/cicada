"""identity 测试共用的替身和组装函数。"""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime

import httpx
from argon2 import PasswordHasher as Argon2
from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from cicada.identity.adapters.crypto.argon2_hasher import Argon2PasswordHasher
from cicada.identity.domain.model import Credential
from cicada.identity.domain.throttle import AttemptStats, ThrottlePolicy
from cicada.identity.module import IdentitySettings, build_identity
from cicada.main import create_app
from cicada.platform.config import Settings
from cicada.platform.modules import BuildContext, DomainModule, ModuleBuilder
from tests.fakes import FakeClock, InMemoryUnitOfWork

TEST_JWT_SECRET = "test-secret-0123456789-abcdefghijklmnopqrstuvwxyz"
GOOD_PASSWORD = "correct horse battery staple"
CSRF_HEADERS = {"X-Cicada-Csrf": "1"}


def login_headers() -> dict[str, str]:
    """浏览器同源写请求会带的头。"""
    return {**CSRF_HEADERS, "Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-origin"}


def fast_argon2() -> Argon2PasswordHasher:
    """低成本参数的 argon2（测试提速）。"""
    return Argon2PasswordHasher(Argon2(time_cost=1, memory_cost=8, parallelism=1))


def identity_config(**overrides: object) -> IdentitySettings:
    """不读环境变量和 .env 的 identity 配置。"""
    values: dict[str, object] = {"jwt_secret": TEST_JWT_SECRET, "cookie_secure": False}
    values.update(overrides)
    return IdentitySettings(_env_file=None, **values)  # type: ignore[call-arg]  # pydantic-settings 参数


@dataclass
class Sleeps:
    """记录全局减速时的等待（不真的等）。"""

    calls: list[float] = field(default_factory=list)

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def identity_builder(
    clock: FakeClock | None = None,
    *,
    config: IdentitySettings | None = None,
    sleeps: Sleeps | None = None,
) -> ModuleBuilder:
    """测试用的 identity 构建函数：低成本 argon2、可选假时钟。"""

    def build(ctx: BuildContext) -> DomainModule:
        return build_identity(
            ctx,
            config or identity_config(),
            hasher=fast_argon2(),
            clock=clock,
            sleep=sleeps,
        )

    return build


@asynccontextmanager
async def app_client(
    settings: Settings, builders: Sequence[ModuleBuilder]
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """创建应用（走 lifespan），返回应用和直连它的客户端。"""
    app = create_app(settings, builders=builders)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def set_password(app: FastAPI, password: str = GOOD_PASSWORD) -> None:
    """通过 identity 导出的 ``cli.set_password`` 设置密码。"""
    setter = app.state.runtime.exports.get("identity", "cli.set_password")
    await setter(password=password)


def cookie_value(response: httpx.Response, name: str) -> str | None:
    """从响应的 Set-Cookie 里取某个 Cookie 的值。"""
    for header in response.headers.get_list("set-cookie"):
        key, _, rest = header.partition("=")
        if key == name:
            return rest.split(";", 1)[0]
    return None


# ---------------------------------------------------------------------------
# 内存版端口
# ---------------------------------------------------------------------------


class InMemoryCredentialStore:
    """内存版 ``CredentialStore`` + ``SessionEpochReader``。"""

    def __init__(self, credential: Credential | None = None) -> None:
        self.credential = credential or Credential(password_hash=None, session_epoch=0)
        self.saves = 0

    async def load(self) -> Credential:
        return self.credential

    async def save(self, credential: Credential) -> None:
        self.credential = credential
        self.saves += 1

    async def current_epoch(self) -> int:
        return self.credential.session_epoch


@dataclass(frozen=True)
class Attempt:
    client_ip: str
    user_agent: str | None
    succeeded: bool
    at: datetime


class InMemoryAttempts:
    """内存版 ``LoginAttemptRepository``，统计口径与 SQL 实现一致。"""

    def __init__(self) -> None:
        self.items: list[Attempt] = []
        self.purged_before: list[datetime] = []

    async def stats(self, client_ip: str, now: datetime) -> AttemptStats:
        last_ok = max(
            (a.at for a in self.items if a.client_ip == client_ip and a.succeeded), default=None
        )
        hour_ago = now - ThrottlePolicy.HOUR_WINDOW
        minute_ago = now - ThrottlePolicy.MINUTE_WINDOW
        ip_fail = [
            a.at
            for a in self.items
            if a.client_ip == client_ip
            and not a.succeeded
            and a.at > hour_ago
            and (last_ok is None or a.at > last_ok)
        ]
        recent = [at for at in ip_fail if at > minute_ago]
        return AttemptStats(
            ip_failures_1m=len(recent),
            ip_oldest_failure_1m=min(recent, default=None),
            ip_failures_1h=len(ip_fail),
            ip_last_failure_at=max(ip_fail, default=None),
            global_failures_1h=sum(1 for a in self.items if not a.succeeded and a.at > hour_ago),
        )

    async def record(
        self, client_ip: str, user_agent: str | None, *, succeeded: bool, at: datetime
    ) -> None:
        self.items.append(Attempt(client_ip, user_agent, succeeded, at))

    async def purge_before(self, cutoff: datetime) -> int:
        self.purged_before.append(cutoff)
        before = len(self.items)
        self.items = [a for a in self.items if a.at >= cutoff]
        return before - len(self.items)


class IdentityTestUnitOfWork(InMemoryUnitOfWork):
    """挂上内存版仓储的 UoW。"""

    def __init__(self) -> None:
        super().__init__()
        self.credentials = InMemoryCredentialStore()
        self.attempts = InMemoryAttempts()


class FakeHasher:
    """可预测的哈希器：``v2$<密码>``；``v1$`` 开头的哈希视为需要重新哈希。"""

    def __init__(self) -> None:
        self.verify_calls = 0

    async def hash(self, password: str) -> str:
        return f"v2${password}"

    async def verify(self, password_hash: str, password: str) -> bool:
        self.verify_calls += 1
        return password_hash.split("$", 1)[1] == password

    def needs_rehash(self, password_hash: str) -> bool:
        return password_hash.startswith("v1$")


def uow_factory(uow: IdentityTestUnitOfWork) -> Callable[[], IdentityTestUnitOfWork]:
    """总是返回同一个内存 UoW 的工厂。"""
    return lambda: uow
