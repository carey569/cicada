"""notifications 领域异常 → (HTTP 状态, 错误码)。"""

from cicada.notifications.domain.errors import (
    InvalidPushEndpointError,
    InvalidPushMessageError,
    InvalidSubscriptionError,
    PushNotConfiguredError,
    PushSubscriptionNotFoundError,
)

ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    PushSubscriptionNotFoundError: (404, "PUSH_SUBSCRIPTION_NOT_FOUND"),
    PushNotConfiguredError: (503, "PUSH_NOT_CONFIGURED"),
    InvalidPushEndpointError: (400, "INVALID_ARGUMENT"),
    InvalidSubscriptionError: (400, "INVALID_ARGUMENT"),
    InvalidPushMessageError: (400, "INVALID_ARGUMENT"),
}
