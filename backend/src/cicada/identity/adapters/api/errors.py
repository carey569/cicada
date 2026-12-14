"""identity 的「异常 → (HTTP 状态, 错误码)」登记。"""

from cicada.identity.domain.errors import (
    DeviceNotFoundError,
    DeviceTokenInvalidError,
    InvalidDeviceNameError,
    LoginFailedError,
    LoginThrottledError,
    PasswordNotSetError,
    SessionInvalidError,
    WeakPasswordError,
)


class CsrfCheckFailedError(Exception):
    """写请求没通过 CSRF 检查（适配器层的异常；中间件直接返回 403，这里登记是为了错误码汇总）。"""

    def __init__(self) -> None:
        super().__init__("请求来源校验失败，请刷新页面后重试")


ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    LoginFailedError: (401, "LOGIN_FAILED"),
    LoginThrottledError: (429, "LOGIN_THROTTLED"),
    PasswordNotSetError: (409, "PASSWORD_NOT_SET"),
    WeakPasswordError: (400, "INVALID_ARGUMENT"),
    SessionInvalidError: (401, "UNAUTHENTICATED"),
    CsrfCheckFailedError: (403, "CSRF_CHECK_FAILED"),
    DeviceTokenInvalidError: (401, "UNAUTHENTICATED"),
    DeviceNotFoundError: (404, "DEVICE_NOT_FOUND"),
    InvalidDeviceNameError: (400, "INVALID_ARGUMENT"),
}
