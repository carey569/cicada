"""identity 的领域异常；错误码登记见 ``adapters/api/errors.py``。"""


class IdentityError(Exception):
    """identity 领域异常的基类。"""


class LoginFailedError(IdentityError):
    """密码不正确。提示文案不区分具体原因。"""

    def __init__(self) -> None:
        super().__init__("密码不正确")


class LoginThrottledError(IdentityError):
    """登录失败次数过多，暂时拒绝。"""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(f"尝试次数过多，请 {retry_after_seconds} 秒后再试")
        self.retry_after_seconds = retry_after_seconds
        self.details = {"retryAfterSeconds": retry_after_seconds}


class PasswordNotSetError(IdentityError):
    """还没有设置过密码（首次部署）。"""

    def __init__(self) -> None:
        super().__init__("还没有设置密码，请先在服务器上执行 cicada set-password")


class WeakPasswordError(IdentityError):
    """新密码不符合密码规则。"""


class SessionInvalidError(IdentityError):
    """会话令牌无效：签名错、格式错、过期，或会话纪元已变。"""

    def __init__(self, reason: str = "未登录或登录已失效") -> None:
        super().__init__(reason)


class DeviceTokenInvalidError(IdentityError):
    """设备令牌无效：不存在、已撤销、所有设备已下线过，或没有这个接口的权限。"""

    def __init__(self) -> None:
        super().__init__("设备未登录或已被撤销，请在 App 里重新登录")


class DeviceNotFoundError(IdentityError):
    """设备不存在或已撤销。"""

    def __init__(self) -> None:
        super().__init__("设备不存在或已撤销")


class InvalidDeviceNameError(IdentityError):
    """设备名不合格。"""
