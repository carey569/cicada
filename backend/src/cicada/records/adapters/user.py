"""``UserContext`` 的实现：从 ``settings`` 表读用户时区（``user.timezone``，默认 Asia/Shanghai）。"""

import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cicada.platform.settings_store import DEFAULT_TIMEZONE, SettingsStore

logger = logging.getLogger(__name__)


class SettingsUserContext:
    """每次读取（用户改时区后立即生效）。"""

    def __init__(self, store: SettingsStore) -> None:
        self._store = store

    async def timezone(self) -> ZoneInfo:
        """用户时区；设置的名字无效时退回默认时区。"""
        name = await self._store.timezone_name()
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("用户时区 %r 无效，按 %s 处理", name, DEFAULT_TIMEZONE)
            return ZoneInfo(DEFAULT_TIMEZONE)
