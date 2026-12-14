"""``DeviceAlerts`` 的实现：调用 notifications 导出的 ``SendNotification`` 用例。

identity 排在所有模块最前面构建（它的中间件要包住其它模块），构建时 notifications 还没有导出，
所以发送时才去取。
"""

import logging

from cicada.notifications.app.send_notification import (
    SendNotification,
    SendNotificationCommand,
)
from cicada.notifications.domain.errors import PushNotConfiguredError
from cicada.platform.modules import ExportRegistry

logger = logging.getLogger(__name__)

NOTIFICATIONS_MODULE = "notifications"
SEND_NOTIFICATION_EXPORT = "send_notification"
ALERT_TAG = "device-idle"
"""同一个 tag 的通知在手机上会替换旧的，不会堆一排。"""
ALERT_TTL_SECONDS = 24 * 3600


class NotificationsDeviceAlerts:
    """推送到所有开启了通知的设备，点开进「我」页。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def send(self, *, title: str, body: str) -> bool:
        """发送；推送没配置或一台都没送达时返回 False。"""
        send = self._exports.require(
            NOTIFICATIONS_MODULE, SEND_NOTIFICATION_EXPORT, SendNotification
        )
        try:
            report = await send(
                SendNotificationCommand(
                    title=title,
                    body=body,
                    url="/settings",
                    tag=ALERT_TAG,
                    data={"kind": "ops"},
                    ttl_seconds=ALERT_TTL_SECONDS,
                    urgency="normal",
                )
            )
        except PushNotConfiguredError as err:
            logger.error("「同步停了」提醒发送失败：%s", err)
            return False
        return report.delivered > 0
