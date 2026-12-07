"""命令行扩展：``cicada notify``（导出名 ``cli.notify``）和 ``cicada rotate-vapid``（``cli.rotate_vapid``）。"""

from cicada.notifications.app.rotate_vapid_keys import RotateVapidKeys
from cicada.notifications.app.send_ops_notification import SendOpsNotification
from cicada.notifications.domain.errors import InvalidPushMessageError, PushNotConfiguredError
from cicada.platform.modules import CommandReport


class OpsNotifyCommand:
    """实现平台的 ``OpsNotifier``：``async (*, title, body) -> CommandReport``。"""

    def __init__(self, send: SendOpsNotification) -> None:
        self._send = send

    async def __call__(self, *, title: str, body: str) -> CommandReport:
        """发送运维通知（``data.kind = "ops"``）。"""
        try:
            report = await self._send(title=title, body=body)
        except (PushNotConfiguredError, InvalidPushMessageError) as err:
            return CommandReport(ok=False, lines=[str(err)])
        if report.delivered == 0 and report.failed == 0 and report.removed == 0:
            return CommandReport(ok=False, lines=["没有已订阅推送的设备"])
        lines = [
            f"已送达 {report.delivered} 台设备，失败 {report.failed} 台，"
            f"清理失效订阅 {report.removed} 个"
        ]
        lines += [
            f"  订阅 {r.subscription_id}: {r.error}" for r in report.results if not r.ok and r.error
        ]
        return CommandReport(ok=report.delivered > 0, lines=lines)


class RotateVapidCommand:
    """``async () -> CommandReport``：更换 VAPID 密钥并清空全部订阅。"""

    def __init__(self, rotate: RotateVapidKeys) -> None:
        self._rotate = rotate

    async def __call__(self) -> CommandReport:
        """执行。"""
        try:
            removed = await self._rotate()
        except PushNotConfiguredError as err:
            return CommandReport(ok=False, lines=[str(err)])
        return CommandReport(
            ok=True,
            lines=[
                f"已生成新的 VAPID 密钥，清除了 {removed} 个旧订阅",
                "请在每台设备上重新打开推送开关",
            ],
        )
