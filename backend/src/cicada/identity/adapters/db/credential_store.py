"""identity 存在 ``settings`` 表里的三个键，键名只出现在这个模块。

| 键 | 值 |
|---|---|
| ``identity.password_hash`` | argon2id 哈希（JSON 字符串） |
| ``identity.session_epoch`` | 会话纪元（整数），改密码、退出所有设备时加一 |
| ``identity.jwt_secret`` | JWT 密钥，首次启动生成；设置了 ``CICADA_JWT_SECRET`` 时不读这个键 |
"""

import secrets

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.identity.domain.model import Credential
from cicada.platform.settings_store import SettingsStore, get_setting, set_setting

PASSWORD_HASH_KEY = "identity.password_hash"  # noqa: S105  键名，不是密码
SESSION_EPOCH_KEY = "identity.session_epoch"
JWT_SECRET_KEY = "identity.jwt_secret"  # noqa: S105  键名，不是密钥


def _epoch_value(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


class SqlCredentialStore:
    """``CredentialStore`` 的实现；绑定在 UoW 的 session 上，与事件同一事务。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def load(self) -> Credential:
        """读取凭据；没设置过密码时哈希为 None、纪元为 0。"""
        password_hash = await get_setting(self._session, PASSWORD_HASH_KEY)
        epoch = await get_setting(self._session, SESSION_EPOCH_KEY)
        return Credential(
            password_hash=password_hash if isinstance(password_hash, str) else None,
            session_epoch=_epoch_value(epoch),
        )

    async def save(self, credential: Credential) -> None:
        """保存哈希和纪元。"""
        if credential.password_hash is not None:
            await set_setting(self._session, PASSWORD_HASH_KEY, credential.password_hash)
        await set_setting(self._session, SESSION_EPOCH_KEY, credential.session_epoch)


class SqlSessionEpochReader:
    """``SessionEpochReader`` 的实现：每次按主键读一行，不缓存。

    不缓存是有意的：``cicada set-password`` 在另一个进程里改了纪元，API 进程下一个请求就要生效。
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def current_epoch(self) -> int:
        """当前会话纪元。"""
        async with self._session_factory() as session:
            return _epoch_value(await get_setting(session, SESSION_EPOCH_KEY))


def generate_jwt_secret() -> str:
    """256 位随机密钥（43 个 base64url 字符）。"""
    return secrets.token_urlsafe(32)


async def load_jwt_secret(store: SettingsStore, override: str | None) -> str:
    """取 JWT 密钥：环境变量 ``CICADA_JWT_SECRET`` 优先；否则读 ``settings``，没有就生成并保存。

    Raises:
        ValueError: ``settings`` 里存的值不是字符串。
    """
    if override:
        return override
    value = await store.get_or_create(JWT_SECRET_KEY, generate_jwt_secret)
    if not isinstance(value, str) or not value:
        raise ValueError(f"settings 里的 {JWT_SECRET_KEY} 不是字符串；删除这个键后重启会重新生成")
    return value
