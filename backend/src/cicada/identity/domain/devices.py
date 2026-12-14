"""设备令牌：给 iPhone 相册同步 App 这类不用网页 Cookie 的客户端（iOS 相册同步设计 §3.1）。

- 用登录密码换一个随机令牌，只在签发时返回一次；服务器只存它的 sha256。
- 每个令牌有一个权限范围（``scope``），只能调用对应的接口；目前只有 ``photo_sync``。
- 撤销：逐个撤销，或「让所有设备下线」（会话纪元加一，签发时记下的纪元对不上就失效）。
- 停了提醒：App 每次同步都会联系服务器；超过 3 天没联系（签名过期、App 被划掉），推送提醒，
  一直没恢复时每 3 天再提醒一次。
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from .errors import InvalidDeviceNameError

MAX_NAME_CHARS = 64
TOUCH_INTERVAL = timedelta(hours=1)
"""「最后使用时间」最多每小时更新一次，不在每个上传请求上写库。"""
IDLE_AFTER = timedelta(days=3)
"""多久没联系算同步停了；停着时也按这个间隔重复提醒。"""


class DeviceScope(StrEnum):
    """设备令牌能调用的接口。"""

    PHOTO_SYNC = "photo_sync"
    """``/api/v1/photo-sync/*``：查询和上传照片。"""


def hash_token(token: str) -> str:
    """令牌 → 存库的 sha256（十六进制）。"""
    return hashlib.sha256(token.encode()).hexdigest()


def clean_name(name: str) -> str:
    """去掉首尾空白，检查长度。

    Raises:
        InvalidDeviceNameError: 为空或超过 64 个字符。
    """
    value = " ".join(name.split())
    if not value or len(value) > MAX_NAME_CHARS:
        raise InvalidDeviceNameError(f"设备名必须是 1 到 {MAX_NAME_CHARS} 个字符")
    return value


@dataclass
class DeviceToken:
    """一个设备令牌（不含明文）。

    Attributes:
        id: 数据库 ID，新建时为 None。
        name: 设备名，如「Carey 的 iPhone」。
        token_hash: 令牌的 sha256。
        scope: 权限范围。
        session_epoch: 签发时的会话纪元。
        created_at: 签发时间。
        last_used_at: 最后使用时间。
        revoked_at: 撤销时间。
        idle_alerted_at: 最近一次「同步停了」提醒的时间。
    """

    id: int | None
    name: str
    token_hash: str
    scope: DeviceScope
    session_epoch: int
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    idle_alerted_at: datetime | None = None

    @classmethod
    def issue(
        cls, name: str, token: str, scope: DeviceScope, session_epoch: int, now: datetime
    ) -> "DeviceToken":
        """签发。

        Raises:
            InvalidDeviceNameError: 设备名不合格。
        """
        return cls(
            id=None,
            name=clean_name(name),
            token_hash=hash_token(token),
            scope=scope,
            session_epoch=session_epoch,
            created_at=now,
        )

    def is_active(self, current_epoch: int) -> bool:
        """没被撤销，并且签发之后没有「让所有设备下线」过。"""
        return self.revoked_at is None and self.session_epoch == current_epoch

    def allows(self, scope: DeviceScope, current_epoch: int) -> bool:
        """有效并且有这个权限。"""
        return self.is_active(current_epoch) and self.scope is scope

    def touch(self, now: datetime) -> bool:
        """记下使用时间；距上次记录不到一小时时不变，返回是否有变化。"""
        if self.last_used_at is not None and now - self.last_used_at < TOUCH_INTERVAL:
            return False
        self.last_used_at = now
        return True

    @property
    def last_seen(self) -> datetime:
        """最后一次联系服务器的时间；还没用过时是签发时间。"""
        return self.last_used_at or self.created_at

    def idle_days(self, now: datetime) -> int:
        """已经几天没联系（取整天）。"""
        return max((now - self.last_seen).days, 0)

    def needs_idle_alert(self, now: datetime, current_epoch: int) -> bool:
        """有效、超过 3 天没联系，并且这次停下来之后还没提醒过或者上次提醒已经过了 3 天。"""
        if not self.is_active(current_epoch) or now - self.last_seen < IDLE_AFTER:
            return False
        alerted = self.idle_alerted_at
        return alerted is None or alerted < self.last_seen or now - alerted >= IDLE_AFTER

    def mark_idle_alerted(self, now: datetime) -> None:
        """记下提醒时间。"""
        self.idle_alerted_at = now

    def revoke(self, now: datetime) -> None:
        """撤销（已撤销的不变）。"""
        if self.revoked_at is None:
            self.revoked_at = now
