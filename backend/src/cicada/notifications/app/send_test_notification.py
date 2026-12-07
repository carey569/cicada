"""用例：设置页「测试推送」。每台设备的正文带上它自己的设备名。"""

from dataclasses import dataclass

from ..domain.errors import PushSubscriptionNotFoundError
from ..domain.model import DeliveryReport, SubscriptionId
from ..domain.payload import PushMessage, topic_for
from .dispatch import Envelope, PushDispatcher, SendOptions
from .ports import VapidKeyStore

TEST_TAG = "test"
TEST_TTL_SECONDS = 60


@dataclass(frozen=True)
class SendTestNotificationCommand:
    """``subscription_id`` 为空时发给全部设备。"""

    subscription_id: SubscriptionId | None = None


class SendTestNotification:
    """发送测试推送，返回每台设备的结果。"""

    def __init__(self, dispatcher: PushDispatcher, vapid: VapidKeyStore) -> None:
        self._dispatcher = dispatcher
        self._vapid = vapid

    async def __call__(self, cmd: SendTestNotificationCommand) -> DeliveryReport:
        """执行。

        Raises:
            PushSubscriptionNotFoundError: 指定的订阅不存在。
            PushNotConfiguredError: 没有可用的 VAPID subject。
        """
        vapid = await self._vapid.get_or_create()
        ids = None if cmd.subscription_id is None else (cmd.subscription_id,)
        targets = await self._dispatcher.load_targets(ids)
        if cmd.subscription_id is not None and not targets:
            raise PushSubscriptionNotFoundError(cmd.subscription_id)
        envelopes = [
            Envelope(
                s,
                PushMessage(
                    title="测试推送",
                    body=f"收到这条说明推送正常 · {s.display_name}",
                    url="/settings",
                    tag=TEST_TAG,
                    data={"kind": "test"},
                ).encode(),
            )
            for s in targets
        ]
        return await self._dispatcher.dispatch(
            envelopes,
            vapid,
            SendOptions(ttl=TEST_TTL_SECONDS, urgency="normal", topic=topic_for(TEST_TAG)),
            kind="test",
            tag=TEST_TAG,
            subject_id="all" if ids is None else str(cmd.subscription_id),
        )
