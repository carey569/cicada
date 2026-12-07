"""用例：给全部（或指定）设备发一条推送。供 reminders 的 ``Notifier`` 适配器和运维命令使用。"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..domain.model import DeliveryReport, SubscriptionId
from ..domain.payload import PushAction, PushMessage, topic_for
from .dispatch import Envelope, PushDispatcher, SendOptions
from .ports import Urgency, VapidKeyStore

MAX_TTL_SECONDS = 28 * 24 * 3600


@dataclass(frozen=True)
class SendNotificationCommand:
    """一条推送。

    Attributes:
        title: 标题。
        body: 正文；载荷超过 3 KB 时会被截断。
        url: 点击通知打开的站内路径，如 ``/reminders/45``。
        tag: 同 tag 的通知互相替换，如 ``reminder-45``。
        data: 至少含 ``kind``（取值见共用约定第 7 节），值都是字符串。
        actions: 通知按钮 ``(action, title)``。
        ttl_seconds: 设备离线时推送服务最多保留多久。
        urgency: Web Push 的 Urgency。
        subscription_ids: 只发给这些订阅；None 表示全部设备。
    """

    title: str
    body: str
    url: str
    tag: str
    data: Mapping[str, str]
    actions: tuple[tuple[str, str], ...] = ()
    ttl_seconds: int = 3600
    urgency: Urgency = "normal"
    subscription_ids: tuple[SubscriptionId, ...] | None = field(default=None)


class SendNotification:
    """发送一条推送，返回送达情况。没有订阅时返回 ``(0, 0, 0)``，不报错。"""

    def __init__(self, dispatcher: PushDispatcher, vapid: VapidKeyStore) -> None:
        self._dispatcher = dispatcher
        self._vapid = vapid

    async def __call__(self, cmd: SendNotificationCommand) -> DeliveryReport:
        """执行。

        Raises:
            InvalidPushMessageError: 推送内容不合法。
            PushNotConfiguredError: 没有可用的 VAPID subject。
        """
        message = PushMessage(
            title=cmd.title,
            body=cmd.body,
            url=cmd.url,
            tag=cmd.tag,
            data=dict(cmd.data),
            actions=tuple(PushAction(action, title) for action, title in cmd.actions),
        )
        payload = message.encode()
        vapid = await self._vapid.get_or_create()
        targets = await self._dispatcher.load_targets(cmd.subscription_ids)
        subject_id = (
            "all"
            if cmd.subscription_ids is None
            else ",".join(str(i) for i in cmd.subscription_ids) or "none"
        )
        options = SendOptions(
            ttl=max(0, min(cmd.ttl_seconds, MAX_TTL_SECONDS)),
            urgency=cmd.urgency,
            topic=topic_for(cmd.tag),
        )
        return await self._dispatcher.dispatch(
            [Envelope(s, payload) for s in targets],
            vapid,
            options,
            kind=message.kind,
            tag=cmd.tag,
            subject_id=subject_id,
        )
