"""用例：敏感操作前重新校验密码（例如导出全部数据）。"""

from cicada.identity.app.login import Login, LoginCommand


class Reauthenticate:
    """用登录同一套校验（含限流和尝试记录）确认密码，不签发新会话。

    密码错误抛 ``LoginFailedError``，被限流抛 ``LoginThrottledError``（都已登记错误码）。
    """

    def __init__(self, login: Login) -> None:
        self._login = login

    async def __call__(self, *, password: str, client_ip: str, user_agent: str | None) -> None:
        """校验密码；成功时什么也不返回。"""
        await self._login(
            LoginCommand(password=password, client_ip=client_ip, user_agent=user_agent)
        )
