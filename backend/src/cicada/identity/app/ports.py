"""identity 用例依赖的端口。实现在 ``adapters/``，测试里用内存版替换。"""

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Protocol, Self

from cicada.identity.domain.model import Credential, Session
from cicada.identity.domain.throttle import AttemptStats


class CredentialStore(Protocol):
    """唯一用户的凭据（存在 ``settings`` 的 ``identity.*`` 键里）。"""

    async def load(self) -> Credential:
        """读取凭据；没设置过密码时 ``password_hash=None``、纪元为 0。"""
        ...

    async def save(self, credential: Credential) -> None:
        """保存凭据（哈希和纪元）。"""
        ...


class SessionEpochReader(Protocol):
    """每个受保护请求都会调用：只读当前会话纪元，不开写事务、不缓存。"""

    async def current_epoch(self) -> int:
        """当前会话纪元（没设置过时为 0）。"""
        ...


class PasswordHasher(Protocol):
    """密码哈希（argon2id）。"""

    async def hash(self, password: str) -> str:
        """计算哈希。"""
        ...

    async def verify(self, password_hash: str, password: str) -> bool:
        """校验密码；不匹配返回 False。"""
        ...

    def needs_rehash(self, password_hash: str) -> bool:
        """哈希参数是否已过时，需要在登录成功后重新哈希。"""
        ...


class TokenIssuer(Protocol):
    """会话令牌（JWT）的签发与解码。"""

    def issue(self, session: Session) -> str:
        """签发令牌。"""
        ...

    def decode(self, token: str) -> Session:
        """解码令牌（不判断过期和纪元，那是 ``Session.is_valid`` 的事）。

        Raises:
            SessionInvalidError: 签名错、算法不对、格式错、缺少必需字段。
        """
        ...


class LoginAttemptRepository(Protocol):
    """登录尝试记录（``login_attempts`` 表）。"""

    async def stats(self, client_ip: str, now: datetime) -> AttemptStats:
        """限流统计；该 IP 只统计最近一次成功登录之后的失败。"""
        ...

    async def record(
        self, client_ip: str, user_agent: str | None, *, succeeded: bool, at: datetime
    ) -> None:
        """记一次尝试。"""
        ...

    async def purge_before(self, cutoff: datetime) -> int:
        """删除 ``cutoff`` 之前的记录，返回删除的行数。"""
        ...


class Clock(Protocol):
    """时钟。"""

    def now(self) -> datetime:
        """带时区的当前 UTC 时间。"""
        ...


class EventLog(Protocol):
    """事件日志（与业务数据同一事务）。"""

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件。"""
        ...


class UnitOfWork(Protocol):
    """一次事务；退出上下文时未提交的修改全部回滚。

    仓储声明为只读属性：实现类里的具体类型（如 ``SqlCredentialStore``）按结构匹配即可。
    """

    @property
    def credentials(self) -> CredentialStore:
        """凭据。"""
        ...

    @property
    def attempts(self) -> LoginAttemptRepository:
        """登录尝试记录。"""
        ...

    @property
    def events(self) -> EventLog:
        """事件日志（与业务数据同一事务）。"""
        ...

    async def __aenter__(self) -> Self:
        """开始事务。"""
        ...

    async def __aexit__(self, *exc_info: object) -> None:
        """结束事务（未提交则回滚）。"""
        ...

    async def commit(self) -> None:
        """提交。"""
        ...


type UnitOfWorkFactory = Callable[[], UnitOfWork]
"""每次调用返回一个新的 UnitOfWork（用例对象是单例，可能被并发调用）。"""

type SessionIdFactory = Callable[[], str]
"""生成会话 ID（JWT 的 jti）。"""
