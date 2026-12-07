"""推送订阅接口的请求、响应模型及转换函数。"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AwareDatetime, Field, field_validator

from cicada.notifications.app.subscribe import SubscribeCommand
from cicada.notifications.app.views import SubscriptionView
from cicada.notifications.domain.model import DeliveryReport
from cicada.platform.api import ApiModel

_ID_PATTERN = r"^[1-9][0-9]{0,17}$"
_B64URL_PATTERN = r"^[A-Za-z0-9_-]+={0,2}$"


class VapidPublicKeyOut(ApiModel):
    """VAPID 公钥。"""

    public_key: str = Field(
        description="base64url 编码的未压缩 P-256 公钥，用作 applicationServerKey"
    )


class SubscriptionKeysIn(ApiModel):
    """``PushSubscription.toJSON().keys``。"""

    # 浏览器 PushSubscription.toJSON() 的键名就是 p256dh；显式指定别名，
    # 否则驼峰别名生成器会把它写成 p256Dh，OpenAPI 和前端生成的类型就对不上了
    p256dh: Annotated[
        str, Field(alias="p256dh", min_length=1, max_length=200, pattern=_B64URL_PATTERN)
    ]
    auth: Annotated[str, Field(min_length=1, max_length=100, pattern=_B64URL_PATTERN)]


class SubscribeIn(ApiModel):
    """新建或更新订阅：浏览器 ``PushSubscription.toJSON()`` 的内容加设备信息。"""

    endpoint: Annotated[str, Field(min_length=1, max_length=2048, description="推送服务地址")]
    expiration_time: int | AwareDatetime | None = Field(
        None, description="过期时间：毫秒时间戳（toJSON 的格式）或 RFC 3339；通常为 null"
    )
    keys: SubscriptionKeysIn
    device_label: Annotated[str | None, Field(max_length=100, description="设备名，如 iPhone")] = (
        None
    )
    user_agent: Annotated[str | None, Field(max_length=500, description="浏览器 UA")] = None

    @field_validator("expiration_time")
    @classmethod
    def _check_expiration(cls, value: int | datetime | None) -> int | datetime | None:
        if isinstance(value, int) and not 0 <= value <= 253_402_300_799_000:
            raise ValueError("expirationTime 超出范围")
        return value

    def to_command(self, header_user_agent: str | None) -> SubscribeCommand:
        """转换为命令。"""
        expiration: datetime | None
        if isinstance(self.expiration_time, int):
            expiration = datetime.fromtimestamp(self.expiration_time / 1000, tz=UTC)
        else:
            expiration = self.expiration_time
        return SubscribeCommand(
            endpoint=self.endpoint,
            p256dh=self.keys.p256dh,
            auth=self.keys.auth,
            expiration_time=expiration,
            user_agent=self.user_agent or header_user_agent,
            device_label=self.device_label,
        )


class SubscribeOut(ApiModel):
    """订阅结果。"""

    id: str
    device_label: str | None
    created_at: datetime | None


class SubscriptionOut(ApiModel):
    """一台已订阅的设备。"""

    id: str
    device_label: str | None
    user_agent: str | None
    created_at: datetime | None
    last_ok_at: datetime | None = Field(description="最近一次推送成功的时间")
    last_error_at: datetime | None
    last_error: str | None
    unhealthy: bool = Field(description="连续失败 5 次以上，需要在那台设备上重新开启推送")

    @classmethod
    def from_view(cls, view: SubscriptionView) -> "SubscriptionOut":
        """结果对象 → 响应。"""
        return cls(
            id=str(view.id),
            device_label=view.device_label,
            user_agent=view.user_agent,
            created_at=view.created_at,
            last_ok_at=view.last_ok_at,
            last_error_at=view.last_error_at,
            last_error=view.last_error,
            unhealthy=view.unhealthy,
        )


class PushTestIn(ApiModel):
    """测试推送：只发给这个订阅；不传时发给全部设备。"""

    subscription_id: Annotated[str | None, Field(pattern=_ID_PATTERN)] = None


class PushTestResultOut(ApiModel):
    """一台设备的测试结果。"""

    subscription_id: str
    ok: bool
    error: str | None


class PushTestOut(ApiModel):
    """测试推送的汇总。"""

    delivered: int
    failed: int
    removed: int
    results: list[PushTestResultOut]

    @classmethod
    def from_report(cls, report: DeliveryReport) -> "PushTestOut":
        """发送结果 → 响应。"""
        return cls(
            delivered=report.delivered,
            failed=report.failed,
            removed=report.removed,
            results=[
                PushTestResultOut(subscription_id=str(r.subscription_id), ok=r.ok, error=r.error)
                for r in report.results
            ],
        )
