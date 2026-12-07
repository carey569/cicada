"""用例（内存版仓储）：Login、VerifySession、SetPassword、Logout。"""

from datetime import timedelta

import pytest

from cicada.identity.adapters.crypto.jwt_issuer import JwtTokenIssuer
from cicada.identity.app.login import Login, LoginCommand
from cicada.identity.app.logout import Logout, LogoutCommand
from cicada.identity.app.set_password import SetPassword, SetPasswordCommand
from cicada.identity.app.verify_session import VerifySession
from cicada.identity.domain.errors import (
    LoginFailedError,
    LoginThrottledError,
    PasswordNotSetError,
    SessionInvalidError,
    WeakPasswordError,
)
from cicada.identity.domain.model import SESSION_TTL, Credential
from tests.fakes import FakeClock
from tests.identity.support import (
    GOOD_PASSWORD,
    TEST_JWT_SECRET,
    FakeHasher,
    IdentityTestUnitOfWork,
    Sleeps,
    uow_factory,
)

IP = "203.0.113.7"


class Harness:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.uow = IdentityTestUnitOfWork()
        self.hasher = FakeHasher()
        self.tokens = JwtTokenIssuer(clock, TEST_JWT_SECRET)
        self.sleeps = Sleeps()
        factory = uow_factory(self.uow)
        self.login = Login(factory, self.hasher, self.tokens, clock, sleep=self.sleeps)
        self.verify = VerifySession(self.tokens, self.uow.credentials, clock)
        self.set_password = SetPassword(factory, self.hasher)
        self.logout = Logout(factory)

    def cmd(self, password: str = GOOD_PASSWORD, ip: str = IP) -> LoginCommand:
        return LoginCommand(password=password, client_ip=ip, user_agent="pytest")

    def event_types(self) -> list[str]:
        return [e.type for e in self.uow.events.events]


@pytest.fixture
def h(fake_clock: FakeClock) -> Harness:
    return Harness(fake_clock)


async def test_login_without_password_set(h: Harness) -> None:
    with pytest.raises(PasswordNotSetError):
        await h.login(h.cmd())


async def test_login_wrong_password_records_failure(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    with pytest.raises(LoginFailedError):
        await h.login(h.cmd("wrong password!!"))
    assert [(a.client_ip, a.succeeded) for a in h.uow.attempts.items] == [(IP, False)]
    assert h.event_types()[-1] == "identity.login.failed"
    assert h.uow.events.events[-1].data["ip"] == IP


async def test_login_success_issues_token(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    result = await h.login(h.cmd())
    session = h.tokens.decode(result.token)
    assert session.epoch == 1
    assert result.expires_at == h.clock.now() + SESSION_TTL
    assert h.event_types()[-1] == "identity.login.succeeded"
    assert h.uow.attempts.purged_before == [h.clock.now() - timedelta(days=90)]
    verified = await h.verify(result.token)
    assert verified.renewed_token is None


async def test_login_rehashes_outdated_hash_without_revoking(h: Harness) -> None:
    h.uow.credentials.credential = Credential(f"v1${GOOD_PASSWORD}", 5)
    result = await h.login(h.cmd())
    assert h.uow.credentials.credential == Credential(f"v2${GOOD_PASSWORD}", 5)
    assert h.tokens.decode(result.token).epoch == 5


async def test_login_throttled_after_five_failures(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    for _ in range(5):
        with pytest.raises(LoginFailedError):
            await h.login(h.cmd("wrong password!!"))
        h.clock.advance(timedelta(seconds=2))
    calls = h.hasher.verify_calls
    with pytest.raises(LoginThrottledError) as info:
        await h.login(h.cmd())
    assert info.value.retry_after_seconds == 50
    assert h.hasher.verify_calls == calls  # 被限流时不做 argon2 校验
    # 其它 IP 不受影响
    await h.login(h.cmd(ip="198.51.100.1"))
    h.clock.advance(timedelta(seconds=51))
    await h.login(h.cmd())


async def test_success_resets_ip_counter(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    for _ in range(4):
        with pytest.raises(LoginFailedError):
            await h.login(h.cmd("wrong password!!"))
    await h.login(h.cmd())
    for _ in range(4):
        with pytest.raises(LoginFailedError):
            await h.login(h.cmd("wrong password!!"))
    await h.login(h.cmd())  # 成功之后重新计数，不会被限流


async def test_global_failures_slow_down(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    for i in range(100):
        await h.uow.attempts.record(
            f"198.51.100.{i % 200}", None, succeeded=False, at=h.clock.now()
        )
    await h.login(h.cmd())
    assert h.sleeps.calls == [3.0]
    assert h.uow.events.events[-1].data["slowDown"] is True


async def test_set_password_revokes_old_sessions(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    token = (await h.login(h.cmd())).token
    await h.set_password(SetPasswordCommand("another strong password"))
    assert h.uow.credentials.credential.session_epoch == 2
    assert h.event_types().count("identity.password.changed") == 2
    with pytest.raises(SessionInvalidError):
        await h.verify(token)


async def test_set_password_rejects_weak_password(h: Harness) -> None:
    with pytest.raises(WeakPasswordError):
        await h.set_password(SetPasswordCommand("short"))
    assert h.uow.credentials.saves == 0


async def test_verify_renews_after_seven_days(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    result = await h.login(h.cmd())
    h.clock.advance(timedelta(days=7))
    verified = await h.verify(result.token)
    assert verified.renewed_token is not None
    renewed = h.tokens.decode(verified.renewed_token)
    assert renewed.session_id != result.session.session_id
    assert renewed.epoch == result.session.epoch
    assert renewed.issued_at == h.clock.now()


async def test_verify_rejects_expired_session(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    result = await h.login(h.cmd())
    h.clock.advance(SESSION_TTL)
    with pytest.raises(SessionInvalidError):
        await h.verify(result.token)


async def test_logout_all_devices_bumps_epoch(h: Harness) -> None:
    await h.set_password(SetPasswordCommand(GOOD_PASSWORD))
    token = (await h.login(h.cmd())).token
    await h.logout(LogoutCommand(all_devices=False))
    await h.verify(token)  # 只清 Cookie，令牌本身仍有效
    await h.logout(LogoutCommand(all_devices=True))
    assert h.event_types()[-1] == "identity.sessions.revoked"
    with pytest.raises(SessionInvalidError):
        await h.verify(token)
