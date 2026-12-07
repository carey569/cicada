"""用例：退出登录（可选「退出所有设备」）。"""

from dataclasses import dataclass

from cicada.identity.app.login import EVENT_SUBJECT
from cicada.identity.app.ports import UnitOfWorkFactory


@dataclass(frozen=True)
class LogoutCommand:
    """退出请求。``all_devices=True`` 时让所有已登录设备的会话失效。"""

    all_devices: bool = False


class Logout:
    """退出登录。

    当前设备退出只需要清除 Cookie（由路由完成），这里什么都不做；
    退出所有设备时把会话纪元加一并写事件 ``identity.sessions.revoked``。
    """

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, cmd: LogoutCommand) -> None:
        """执行退出。"""
        if not cmd.all_devices:
            return
        async with self._uow() as uow:
            credential = await uow.credentials.load()
            await uow.credentials.save(credential.revoked_all())
            await uow.events.append("identity.sessions.revoked", *EVENT_SUBJECT, {})
            await uow.commit()
