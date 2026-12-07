"""用例：运维告警推送（``cicada notify``，``data.kind = "ops"``）。"""

from ..domain.model import DeliveryReport
from .send_notification import SendNotification, SendNotificationCommand

OPS_TAG = "ops"
OPS_TTL_SECONDS = 24 * 3600


class SendOpsNotification:
    """给全部设备发一条运维通知。"""

    def __init__(self, send: SendNotification) -> None:
        self._send = send

    async def __call__(self, *, title: str, body: str) -> DeliveryReport:
        """执行。

        Raises:
            InvalidPushMessageError: 标题为空。
            PushNotConfiguredError: 没有可用的 VAPID subject。
        """
        return await self._send(
            SendNotificationCommand(
                title=title,
                body=body,
                url="/settings",
                tag=OPS_TAG,
                data={"kind": "ops"},
                ttl_seconds=OPS_TTL_SECONDS,
                urgency="high",
            )
        )
