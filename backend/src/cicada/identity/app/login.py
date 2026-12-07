"""用例：登录。"""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from cicada.identity.app.ports import (
    Clock,
    PasswordHasher,
    SessionIdFactory,
    TokenIssuer,
    UnitOfWorkFactory,
)
from cicada.identity.domain.errors import LoginFailedError, LoginThrottledError
from cicada.identity.domain.model import Session
from cicada.identity.domain.throttle import ThrottlePolicy

logger = logging.getLogger(__name__)

ATTEMPTS_RETENTION = timedelta(days=90)
"""登录尝试记录保留 90 天；每次登录成功时顺手清理更早的。"""

EVENT_SUBJECT = ("credential", "owner")


def new_session_id() -> str:
    """新的会话 ID（JWT 的 jti）。"""
    return secrets.token_urlsafe(16)


@dataclass(frozen=True)
class LoginCommand:
    """登录请求。"""

    password: str
    client_ip: str
    user_agent: str | None


@dataclass(frozen=True)
class LoginResult:
    """登录成功：会话令牌和过期时间。"""

    token: str
    session: Session

    @property
    def expires_at(self) -> datetime:
        """会话过期时间。"""
        return self.session.expires_at


class Login:
    """校验密码并签发会话。

    两个短事务：先读限流统计和凭据，事务外做 argon2 校验（线程里执行），再写尝试记录和事件。
    """

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        hasher: PasswordHasher,
        tokens: TokenIssuer,
        clock: Clock,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        session_ids: SessionIdFactory = new_session_id,
    ) -> None:
        self._uow = uow
        self._hasher = hasher
        self._tokens = tokens
        self._clock = clock
        self._sleep = sleep
        self._session_ids = session_ids

    async def __call__(self, cmd: LoginCommand) -> LoginResult:
        """执行登录。

        Raises:
            LoginThrottledError: 该 IP 失败次数过多。
            PasswordNotSetError: 还没有设置过密码。
            LoginFailedError: 密码不正确。
        """
        now = self._clock.now()
        async with self._uow() as uow:
            stats = await uow.attempts.stats(cmd.client_ip, now)
            credential = await uow.credentials.load()
        decision = ThrottlePolicy.decide(stats, now)
        if not decision.allowed:
            logger.warning(
                "登录被限流 ip=%s retry_after=%s", cmd.client_ip, decision.retry_after_seconds
            )
            raise LoginThrottledError(decision.retry_after_seconds)
        if decision.slow_down:
            logger.warning("最近 1 小时登录失败 %s 次，所有登录减速", stats.global_failures_1h)
            await self._sleep(ThrottlePolicy.SLOW_DOWN_SECONDS)
        password_hash = credential.require_password()
        ok = await self._hasher.verify(password_hash, cmd.password)
        async with self._uow() as uow:
            await uow.attempts.record(cmd.client_ip, cmd.user_agent, succeeded=ok, at=now)
            await uow.events.append(
                "identity.login.succeeded" if ok else "identity.login.failed",
                *EVENT_SUBJECT,
                {"ip": cmd.client_ip, "slowDown": decision.slow_down},
            )
            if ok:
                if self._hasher.needs_rehash(password_hash):
                    credential = credential.with_hash(await self._hasher.hash(cmd.password))
                    await uow.credentials.save(credential)
                await uow.attempts.purge_before(now - ATTEMPTS_RETENTION)
            await uow.commit()
        if not ok:
            raise LoginFailedError
        session = Session.start(self._session_ids(), credential.session_epoch, now)
        return LoginResult(token=self._tokens.issue(session), session=session)
