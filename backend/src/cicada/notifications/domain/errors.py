"""notifications 领域异常。错误码在 ``adapters/api/errors.py`` 登记。"""


class NotificationsError(Exception):
    """notifications 领域异常的基类。"""


class PushSubscriptionNotFoundError(NotificationsError):
    """推送订阅不存在。"""

    def __init__(self, subscription_id: int) -> None:
        super().__init__(f"推送订阅 {subscription_id} 不存在")
        self.subscription_id = subscription_id


class PushNotConfiguredError(NotificationsError):
    """没有可用的 VAPID subject（``CICADA_VAPID_SUBJECT`` 和 ``CICADA_PUBLIC_ORIGIN`` 都不可用）。"""

    def __init__(self) -> None:
        super().__init__(
            "推送尚未配置：请设置 CICADA_VAPID_SUBJECT（mailto: 或 https: 地址），"
            "或把 CICADA_PUBLIC_ORIGIN 设为 https 地址"
        )


class InvalidPushEndpointError(NotificationsError):
    """订阅的 endpoint 不是 https，或者指向内网、回环等不允许访问的地址。"""


class InvalidSubscriptionError(NotificationsError):
    """订阅内容不合法（密钥格式不对等）。"""


class InvalidPushMessageError(NotificationsError):
    """推送内容不合法（缺少 ``data.kind``、kind 未登记、链接不是站内路径等）。"""
