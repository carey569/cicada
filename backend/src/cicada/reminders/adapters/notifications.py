"""``Notifier`` 的实现：调用 notifications 导出的 ``SendNotification`` 用例。"""

import logging

from cicada.notifications.app.send_notification import (
    SendNotification,
    SendNotificationCommand,
)
from cicada.notifications.domain.errors import PushNotConfiguredError
from cicada.platform.modules import ExportRegistry
from cicada.reminders.app.ports import DeliveryReport, Notification

logger = logging.getLogger(__name__)

NOTIFICATIONS_MODULE = "notifications"
SEND_NOTIFICATION_EXPORT = "send_notification"


class NotificationsNotifier:
    """把 reminders 的 ``Notification`` 转成 notifications 的命令（载荷格式见共用约定第 7 节）。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._send = exports.require(
            NOTIFICATIONS_MODULE, SEND_NOTIFICATION_EXPORT, SendNotification
        )

    async def notify(self, notification: Notification) -> DeliveryReport:
        """发送；推送没配置时记日志并按「没有送达」处理，提醒照样进入 fired。"""
        data = {"kind": notification.kind}
        if notification.reminder_id is not None:
            data["reminderId"] = notification.reminder_id
        if notification.fire_id is not None:
            data["fireId"] = notification.fire_id
        command = SendNotificationCommand(
            title=notification.title,
            body=notification.body,
            url=notification.url,
            tag=notification.tag,
            data=data,
            actions=tuple((a.action, a.title) for a in notification.actions),
            ttl_seconds=notification.ttl_seconds,
            urgency=notification.urgency,
        )
        try:
            report = await self._send(command)
        except PushNotConfiguredError as err:
            logger.error("提醒推送失败：%s", err)
            return DeliveryReport(delivered=0, failed=0, removed=0)
        return DeliveryReport(
            delivered=report.delivered, failed=report.failed, removed=report.removed
        )
