"""identity 的 UnitOfWork：凭据、登录尝试记录、设备令牌、事件同一事务。"""

from sqlalchemy.ext.asyncio import AsyncSession

from cicada.identity.adapters.db.attempts import SqlLoginAttemptRepository
from cicada.identity.adapters.db.credential_store import SqlCredentialStore
from cicada.identity.adapters.db.devices import SqlDeviceTokenRepository
from cicada.platform.db import SqlAlchemyUnitOfWork


class IdentityUnitOfWork(SqlAlchemyUnitOfWork):
    """实现 ``cicada.identity.app.ports.UnitOfWork``。"""

    credentials: SqlCredentialStore
    attempts: SqlLoginAttemptRepository
    devices: SqlDeviceTokenRepository

    def _bind_repositories(self, session: AsyncSession) -> None:
        self.credentials = SqlCredentialStore(session)
        self.attempts = SqlLoginAttemptRepository(session)
        self.devices = SqlDeviceTokenRepository(session)
