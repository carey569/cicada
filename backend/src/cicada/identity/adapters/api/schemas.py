"""identity 接口的请求、响应模型。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from cicada.platform.api import ApiModel


class LoginIn(ApiModel):
    """登录请求。"""

    password: str = Field(
        min_length=1, max_length=256, description="登录密码；超过 256 个字符直接 400"
    )


class LoginOut(ApiModel):
    """登录结果（令牌在 HttpOnly Cookie 里，不出现在响应体）。"""

    expires_at: datetime = Field(description="会话过期时间（RFC 3339）")


class LogoutIn(ApiModel):
    """退出请求（请求体可以省略）。"""

    all_devices: bool = Field(False, description="是否让所有已登录的设备都退出")


class MeOut(ApiModel):
    """当前登录状态。"""

    authenticated: bool = Field(True, description="是否已登录（未登录时接口直接返回 401）")
    expires_at: datetime | None = Field(
        description="会话过期时间（RFC 3339）；用设备令牌登录时为 null（30 天没用才失效）"
    )
    timezone: str = Field(description="用户时区（IANA 名称），如 Asia/Shanghai")


type DeviceScopeLiteral = Literal["photo_sync", "app"]


class IssueDeviceIn(ApiModel):
    """用登录密码换设备令牌（iPhone App 登录）。"""

    password: str = Field(min_length=1, max_length=256, description="登录密码")
    name: str = Field(min_length=1, max_length=64, description="设备名，如「Carey 的 iPhone」")
    scope: DeviceScopeLiteral = Field(
        "photo_sync", description="权限范围：photo_sync 只能同步照片；app 能调用全部接口"
    )


class DeviceOut(ApiModel):
    """一个设备。"""

    id: str
    name: str
    scope: DeviceScopeLiteral = Field(
        description="权限范围：photo_sync 只能同步照片；app 能调用全部接口"
    )
    created_at: datetime
    last_used_at: datetime | None
    photo_sync_enabled: bool = Field(description="App 里的「自动同步」是否开着")
    photo_sync_seen_at: datetime | None = Field(description="最近一次同步照片的时间")
    current: bool = Field(False, description="是不是发出这个请求的设备")


class IssuedDeviceOut(DeviceOut):
    """签发结果；``token`` 只返回这一次。"""

    token: str = Field(description="设备令牌，请求时放在 Authorization: Bearer 头里")


class DevicePatchIn(ApiModel):
    """App 报告自己的「自动同步」开关。"""

    photo_sync_enabled: bool = Field(description="「自动同步」是否开着")


class DeviceListOut(ApiModel):
    """有效的设备。"""

    items: list[DeviceOut]
