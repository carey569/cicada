"""用例返回给适配器的结果对象（不直接暴露领域对象）。"""

from dataclasses import dataclass
from datetime import datetime

from ..domain.model import PushSubscription, SubscriptionId


@dataclass(frozen=True)
class SubscriptionView:
    """一台已订阅设备的状态（设置页展示用）。"""

    id: SubscriptionId
    device_label: str | None
    user_agent: str | None
    created_at: datetime | None
    last_ok_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    unhealthy: bool


def to_view(subscription: PushSubscription) -> SubscriptionView:
    """领域对象 → 结果对象。"""
    if subscription.id is None:  # pragma: no cover  保存后才会转换
        raise ValueError("订阅还没有 ID")
    return SubscriptionView(
        id=subscription.id,
        device_label=subscription.device_label,
        user_agent=subscription.user_agent,
        created_at=subscription.created_at,
        last_ok_at=subscription.last_ok_at,
        last_error_at=subscription.last_error_at,
        last_error=subscription.last_error,
        unhealthy=subscription.unhealthy,
    )
