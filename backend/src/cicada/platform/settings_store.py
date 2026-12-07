"""``settings`` 表的读写：键值配置（值为 jsonb）。

键的命名和归属见共用约定 §2。各领域不要在业务代码里到处拼键名，而是在自己的适配器里
包一层有类型的访问器（例如 identity 的 ``CredentialStore``），键名只出现在那一个地方。
"""

from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.jsonvalue import JsonValue, dumps_json

USER_TIMEZONE_KEY = "user.timezone"
USER_LOCALE_KEY = "user.locale"
BACKUP_LAST_SUCCESS_KEY = "platform.backup.last_success_at"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_LOCALE = "zh-CN"


def cron_last_run_key(name: str) -> str:
    """定时项上次执行时间的键。"""
    return f"platform.cron.{name}.last_run_at"


async def get_setting(session: AsyncSession, key: str) -> JsonValue | None:
    """在给定 session（事务）里读取一个键；不存在时返回 None。"""
    result = await session.execute(
        text("SELECT value FROM settings WHERE key = :key"), {"key": key}
    )
    row = result.one_or_none()
    if row is None:
        return None
    value: JsonValue = row.value
    return value


async def set_setting(session: AsyncSession, key: str, value: JsonValue) -> None:
    """在给定 session（事务）里写入一个键（存在则覆盖）。"""
    await session.execute(
        text(
            "INSERT INTO settings (key, value, updated_at) VALUES (:key, CAST(:value AS jsonb), now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
        ),
        {"key": key, "value": dumps_json(value)},
    )


class SettingsStore:
    """``settings`` 表的读写；每次调用自带短事务。需要和业务数据同一事务时用 ``get_setting`` / ``set_setting``。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, key: str) -> JsonValue | None:
        """读取一个键；不存在时返回 None。"""
        async with self._session_factory() as session:
            return await get_setting(session, key)

    async def set(self, key: str, value: JsonValue) -> None:
        """写入一个键（存在则覆盖）。"""
        async with self._session_factory() as session, session.begin():
            await set_setting(session, key, value)

    async def delete(self, key: str) -> bool:
        """删除一个键；返回是否存在过。"""
        async with self._session_factory() as session, session.begin():
            result = await session.execute(
                text("DELETE FROM settings WHERE key = :key RETURNING key"), {"key": key}
            )
            return result.one_or_none() is not None

    async def get_or_create(self, key: str, factory: Callable[[], JsonValue]) -> JsonValue:
        """不存在时用 ``factory`` 生成并写入；并发时以先写入的为准。

        用于首次启动自动生成的密钥（``identity.jwt_secret``、``notifications.vapid``）。
        """
        existing = await self.get(key)
        if existing is not None:
            return existing
        async with self._session_factory() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO settings (key, value) VALUES (:key, CAST(:value AS jsonb)) "
                    "ON CONFLICT (key) DO NOTHING"
                ),
                {"key": key, "value": dumps_json(factory())},
            )
            return await get_setting(session, key)

    async def timezone_name(self) -> str:
        """用户时区（IANA 名称），默认 ``Asia/Shanghai``。"""
        value = await self.get(USER_TIMEZONE_KEY)
        return value if isinstance(value, str) and value else DEFAULT_TIMEZONE
