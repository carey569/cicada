"""设备令牌：给 iPhone App 这类不用网页 Cookie 的客户端。

iOS 相册同步设计 §3.1，iPhone 原生 App 设计 §3.1、§3.2。

- 用登录密码换一个随机令牌，只在签发时返回一次；服务器只存它的 sha256。
- 每个令牌有一个权限范围（``scope``）：``photo_sync`` 只能同步照片，``app`` 能调用全部接口。
- 失效：逐个撤销；「让所有设备下线」（会话纪元加一，签发时记下的纪元对不上就失效）；
  30 天没用过（和网页会话的滑动有效期一致）。
- 停了提醒：开着相册同步的 App 每次同步都会联系服务器；超过 3 天没联系（签名过期、App 被划掉），
  推送提醒，一直没恢复时每 3 天再提醒一次。只看相册同步，不看 App 的其它请求。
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
EXPIRE_AFTER = timedelta(days=30)
"""多久没用过令牌就失效。"""


class DeviceScope(StrEnum):
    """设备令牌能调用的接口。"""

    PHOTO_SYNC = "photo_sync"
    """``/api/v1/photo-sync/*``：查询和上传照片。"""
    APP = "app"
    """全部 ``/api/v1/*`` 接口（iPhone 原生 App），包括相册同步。"""

    def covers(self, required: "DeviceScope") -> bool:
        """有这个权限范围的令牌能不能调用要求 ``required`` 的接口。"""
        return self is DeviceScope.APP or self is required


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
        photo_sync_enabled: App 里的「自动同步」是否开着；只有开着才提醒「同步停了」。
        photo_sync_seen_at: 最近一次调用相册同步接口的时间。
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
    photo_sync_enabled: bool = False
    photo_sync_seen_at: datetime | None = None

    @classmethod
    def issue(
        cls, name: str, token: str, scope: DeviceScope, session_epoch: int, now: datetime
    ) -> "DeviceToken":
        """签发。只能同步照片的令牌一签发就算开着同步；App 令牌等 App 报告开关状态。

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
            photo_sync_enabled=scope is DeviceScope.PHOTO_SYNC,
        )

    def is_active(self, current_epoch: int) -> bool:
        """没被撤销，并且签发之后没有「让所有设备下线」过。"""
        return self.revoked_at is None and self.session_epoch == current_epoch

    def is_expired(self, now: datetime) -> bool:
        """30 天没用过。"""
        return now - self.last_seen >= EXPIRE_AFTER

    def is_usable(self, current_epoch: int, now: datetime) -> bool:
        """有效并且没过期。"""
        return self.is_active(current_epoch) and not self.is_expired(now)

    def allows(self, scope: DeviceScope, current_epoch: int, now: datetime) -> bool:
        """有效、没过期，并且权限范围覆盖 ``scope``。"""
        return self.is_usable(current_epoch, now) and self.scope.covers(scope)

    def touch(self, now: datetime, *, photo_sync: bool = False) -> bool:
        """记下使用时间（调用的是相册同步接口时也记下同步时间）。

        距上次记录不到一小时时不变，返回是否有变化。
        """
        changed = False
        if self.last_used_at is None or now - self.last_used_at >= TOUCH_INTERVAL:
            self.last_used_at = now
            changed = True
        seen = self.photo_sync_seen_at
        if photo_sync and (seen is None or now - seen >= TOUCH_INTERVAL):
            self.photo_sync_seen_at = now
            changed = True
        return changed

    def set_photo_sync(self, enabled: bool, now: datetime) -> None:
        """App 打开或关闭了「自动同步」。打开时从现在开始算有没有停。"""
        if enabled and not self.photo_sync_enabled:
            self.photo_sync_seen_at = now
        self.photo_sync_enabled = enabled

    @property
    def last_seen(self) -> datetime:
        """最后一次联系服务器的时间；还没用过时是签发时间。"""
        return self.last_used_at or self.created_at

    @property
    def photo_sync_last_seen(self) -> datetime:
        """最后一次同步照片的时间；还没同步过时是签发时间。"""
        return self.photo_sync_seen_at or self.created_at

    def idle_days(self, now: datetime) -> int:
        """相册同步已经几天没联系（取整天）。"""
        return max((now - self.photo_sync_last_seen).days, 0)

    def needs_idle_alert(self, now: datetime, current_epoch: int) -> bool:
        """要不要提醒「同步停了」。

        有效、开着自动同步、超过 3 天没同步，并且这次停下来之后还没提醒过或者上次提醒已经过了 3 天。
        """
        if not self.is_usable(current_epoch, now) or not self.photo_sync_enabled:
            return False
        seen = self.photo_sync_last_seen
        if now - seen < IDLE_AFTER:
            return False
        alerted = self.idle_alerted_at
        return alerted is None or alerted < seen or now - alerted >= IDLE_AFTER

    def mark_idle_alerted(self, now: datetime) -> None:
        """记下提醒时间。"""
        self.idle_alerted_at = now

    def revoke(self, now: datetime) -> None:
        """撤销（已撤销的不变）。"""
        if self.revoked_at is None:
            self.revoked_at = now
