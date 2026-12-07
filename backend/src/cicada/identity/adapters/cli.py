"""命令行扩展：``cicada set-password``（导出名 ``cli.set_password``）和
``cicada revoke-sessions``（导出名 ``cli.revoke_sessions``，命令行入口待集成者添加）。

交互输入（两次、不回显）和 ``--stdin`` 由平台的 ``cicada/cli.py`` 负责，这里只拿到密码字符串。
"""

from cicada.identity.app.logout import Logout, LogoutCommand
from cicada.identity.app.set_password import SetPassword, SetPasswordCommand
from cicada.identity.domain.errors import WeakPasswordError
from cicada.platform.modules import CommandReport

CLI_REVOKE_SESSIONS = "cli.revoke_sessions"
"""``cicada revoke-sessions``：只把会话纪元加一（手机丢了但不想改密码时用）。"""


class PasswordSetterCommand:
    """实现平台的 ``PasswordSetter`` 协议：``async (*, password) -> CommandReport``。"""

    def __init__(self, set_password: SetPassword) -> None:
        self._set_password = set_password

    async def __call__(self, *, password: str) -> CommandReport:
        """设置密码。

        Raises:
            ValueError: 密码不符合规则（消息由命令行直接显示）。
        """
        try:
            await self._set_password(SetPasswordCommand(password=password))
        except WeakPasswordError as err:
            raise ValueError(str(err)) from err
        return CommandReport(ok=True, lines=["已设置密码。所有已登录的设备都已退出，请重新登录。"])


class RevokeSessionsCommand:
    """``async () -> CommandReport``：让所有已登录的设备退出，不改密码。"""

    def __init__(self, logout: Logout) -> None:
        self._logout = logout

    async def __call__(self) -> CommandReport:
        """把会话纪元加一。"""
        await self._logout(LogoutCommand(all_devices=True))
        return CommandReport(ok=True, lines=["所有已登录的设备都已退出，请重新登录。"])
