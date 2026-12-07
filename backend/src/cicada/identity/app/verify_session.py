"""用例：校验会话（鉴权中间件在每个受保护请求上调用）。"""

from dataclasses import dataclass

from cicada.identity.app.login import new_session_id
from cicada.identity.app.ports import Clock, SessionEpochReader, SessionIdFactory, TokenIssuer
from cicada.identity.domain.errors import SessionInvalidError
from cicada.identity.domain.model import Session


@dataclass(frozen=True)
class VerifiedSession:
    """通过校验的会话。

    Attributes:
        session: 当前有效的会话（需要续期时是新签发的那个）。
        renewed_token: 需要续期时的新令牌，由中间件通过 ``Set-Cookie`` 下发；否则为 None。
    """

    session: Session
    renewed_token: str | None = None


class VerifySession:
    """解码令牌，检查过期和会话纪元；签发超过 7 天的令牌给出续期令牌。"""

    def __init__(
        self,
        tokens: TokenIssuer,
        epochs: SessionEpochReader,
        clock: Clock,
        *,
        session_ids: SessionIdFactory = new_session_id,
    ) -> None:
        self._tokens = tokens
        self._epochs = epochs
        self._clock = clock
        self._session_ids = session_ids

    async def __call__(self, token: str) -> VerifiedSession:
        """校验令牌。

        Raises:
            SessionInvalidError: 令牌无效、已过期，或会话纪元已变（改过密码、退出过所有设备）。
        """
        session = self._tokens.decode(token)
        now = self._clock.now()
        epoch = await self._epochs.current_epoch()
        if not session.is_valid(now, epoch):
            raise SessionInvalidError
        if session.needs_renewal(now):
            renewed = Session.start(self._session_ids(), epoch, now)
            return VerifiedSession(renewed, self._tokens.issue(renewed))
        return VerifiedSession(session)
