"""identity 接口的请求、响应模型。"""

from datetime import datetime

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
    expires_at: datetime = Field(description="会话过期时间（RFC 3339）")
    timezone: str = Field(description="用户时区（IANA 名称），如 Asia/Shanghai")
