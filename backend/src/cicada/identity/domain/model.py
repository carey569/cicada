"""identity 的领域对象：凭据、会话、密码规则。"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from cicada.identity.domain.errors import PasswordNotSetError, WeakPasswordError

SESSION_TTL = timedelta(days=30)
"""会话令牌有效期。"""
RENEW_AFTER = timedelta(days=7)
"""签发超过这个时长的令牌，在下一次通过校验的请求里续期。"""


@dataclass(frozen=True)
class Credential:
    """唯一用户的凭据。

    Attributes:
        password_hash: argon2 哈希；None 表示还没设置过密码。
        session_epoch: 会话纪元；加一即让所有旧会话失效。
    """

    password_hash: str | None
    session_epoch: int

    def require_password(self) -> str:
        """返回密码哈希。

        Raises:
            PasswordNotSetError: 还没有设置过密码。
        """
        if self.password_hash is None:
            raise PasswordNotSetError
        return self.password_hash

    def with_hash(self, new_hash: str) -> "Credential":
        """参数升级后的透明重新哈希：只换哈希，不让会话失效。"""
        return Credential(password_hash=new_hash, session_epoch=self.session_epoch)

    def rotated(self, new_hash: str) -> "Credential":
        """改密码：换哈希，同时让旧会话全部失效。"""
        return Credential(password_hash=new_hash, session_epoch=self.session_epoch + 1)

    def revoked_all(self) -> "Credential":
        """退出所有设备：哈希不变，旧会话全部失效。"""
        return Credential(password_hash=self.password_hash, session_epoch=self.session_epoch + 1)


@dataclass(frozen=True)
class Session:
    """一次登录会话（对应一个 JWT）。

    Attributes:
        session_id: JWT 的 jti，用于日志关联。
        epoch: 签发时的会话纪元。
        issued_at: 签发时间（UTC）。
        expires_at: 过期时间（UTC）。
    """

    session_id: str
    epoch: int
    issued_at: datetime
    expires_at: datetime

    @classmethod
    def start(cls, session_id: str, epoch: int, now: datetime) -> "Session":
        """从 ``now`` 开始的新会话，有效期 ``SESSION_TTL``。"""
        return cls(session_id=session_id, epoch=epoch, issued_at=now, expires_at=now + SESSION_TTL)

    def is_valid(self, now: datetime, current_epoch: int) -> bool:
        """没过期，并且纪元与当前一致。"""
        return now < self.expires_at and self.epoch == current_epoch

    def needs_renewal(self, now: datetime) -> bool:
        """签发已满 ``RENEW_AFTER``，需要续期。"""
        return now - self.issued_at >= RENEW_AFTER


class PasswordPolicy:
    """密码规则：12–256 位，不能是空白，至少 4 种不同字符。"""

    MIN_LENGTH = 12
    MAX_LENGTH = 256
    MIN_DISTINCT_CHARS = 4

    @classmethod
    def check(cls, password: str) -> None:
        """检查新密码。

        Raises:
            WeakPasswordError: 不符合规则，消息说明原因。
        """
        if not cls.MIN_LENGTH <= len(password) <= cls.MAX_LENGTH:
            raise WeakPasswordError(f"密码长度需在 {cls.MIN_LENGTH}–{cls.MAX_LENGTH} 之间")
        if password.strip() == "" or len(set(password)) < cls.MIN_DISTINCT_CHARS:
            raise WeakPasswordError("密码过于简单")
