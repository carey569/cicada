"""notifications 领域模型：推送订阅、VAPID 密钥、发送结果。"""

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime

from .errors import InvalidSubscriptionError

type SubscriptionId = int

UNHEALTHY_AFTER_FAILURES = 5
"""连续失败达到这个次数，设置页提示该设备需要重新开启推送。"""
MAX_ERROR_LENGTH = 500
MAX_DEVICE_LABEL_LENGTH = 100
MAX_USER_AGENT_LENGTH = 500
_P256_UNCOMPRESSED_LENGTH = 65
_AUTH_SECRET_MIN_LENGTH = 16


def _b64url_decode(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _check_keys(p256dh: str, auth: str) -> None:
    """检查浏览器给的公钥和认证密钥（base64url）格式。"""
    try:
        public = _b64url_decode(p256dh)
        secret = _b64url_decode(auth)
    except (binascii.Error, ValueError, UnicodeEncodeError) as err:
        raise InvalidSubscriptionError("订阅密钥不是合法的 base64url") from err
    if len(public) != _P256_UNCOMPRESSED_LENGTH or public[0] != 0x04:
        raise InvalidSubscriptionError("p256dh 必须是未压缩的 P-256 公钥")
    if len(secret) < _AUTH_SECRET_MIN_LENGTH:
        raise InvalidSubscriptionError("auth 密钥长度不对")


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value[:limit] or None


@dataclass
class PushSubscription:
    """一台设备上浏览器的推送订阅。"""

    id: SubscriptionId | None
    endpoint: str
    p256dh: str
    auth: str
    expiration_time: datetime | None
    user_agent: str | None
    device_label: str | None
    failure_count: int = 0
    last_ok_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def new(
        cls,
        *,
        endpoint: str,
        p256dh: str,
        auth: str,
        expiration_time: datetime | None,
        user_agent: str | None,
        device_label: str | None,
        now: datetime,
    ) -> "PushSubscription":
        """新建订阅（endpoint 的安全检查由应用层的 ``EndpointGuard`` 负责）。

        Raises:
            InvalidSubscriptionError: 密钥格式不对。
        """
        _check_keys(p256dh, auth)
        return cls(
            id=None,
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            expiration_time=expiration_time,
            user_agent=_clip(user_agent, MAX_USER_AGENT_LENGTH),
            device_label=_clip(device_label, MAX_DEVICE_LABEL_LENGTH),
            created_at=now,
            updated_at=now,
        )

    def refresh(
        self,
        *,
        p256dh: str,
        auth: str,
        expiration_time: datetime | None,
        user_agent: str | None,
        device_label: str | None,
        now: datetime,
    ) -> None:
        """同一个 endpoint 再次订阅：更新密钥、UA、设备名，清零失败次数。"""
        _check_keys(p256dh, auth)
        self.p256dh = p256dh
        self.auth = auth
        self.expiration_time = expiration_time
        self.user_agent = _clip(user_agent, MAX_USER_AGENT_LENGTH) or self.user_agent
        self.device_label = _clip(device_label, MAX_DEVICE_LABEL_LENGTH) or self.device_label
        self.failure_count = 0
        self.updated_at = now

    def record_success(self, now: datetime) -> None:
        """推送成功：失败次数清零。"""
        self.failure_count = 0
        self.last_ok_at = now
        self.updated_at = now

    def record_failure(self, now: datetime, error: str) -> None:
        """推送失败（订阅仍然有效）：累计连续失败次数。"""
        self.failure_count += 1
        self.last_error_at = now
        self.last_error = error[:MAX_ERROR_LENGTH]
        self.updated_at = now

    @property
    def unhealthy(self) -> bool:
        """连续失败太多次，需要在那台设备上重新开启推送。"""
        return self.failure_count >= UNHEALTHY_AFTER_FAILURES

    @property
    def display_name(self) -> str:
        """给人看的设备名。"""
        return self.device_label or "未命名设备"


@dataclass(frozen=True)
class VapidKeys:
    """VAPID 密钥对和 subject。

    Attributes:
        public_key: 未压缩的 P-256 公钥，base64url（无填充），前端用作 ``applicationServerKey``。
        private_key: P-256 私钥的 32 字节原始值，base64url（无填充）。
        subject: ``mailto:`` 或 ``https:`` 地址，写进 VAPID JWT 的 ``sub``。
    """

    public_key: str
    private_key: str
    subject: str


@dataclass(frozen=True)
class DeliveryResult:
    """一台设备的发送结果。"""

    subscription_id: SubscriptionId
    ok: bool
    removed: bool
    error: str | None


@dataclass(frozen=True)
class DeliveryReport:
    """一次发送的汇总：送达设备数、失败设备数、因失效被删除的订阅数，以及每台设备的结果。"""

    delivered: int
    failed: int
    removed: int
    results: tuple[DeliveryResult, ...] = ()
