"""FastAPI 依赖：读取鉴权中间件放进请求 state 的会话（只在 identity 的路由里用）。

其它领域的路由不需要它：中间件已经保证到达路由的请求都登录过了。
"""

from fastapi import Request

from cicada.identity.app.devices import VerifiedDevice
from cicada.identity.app.verify_session import VerifiedSession
from cicada.identity.domain.errors import SessionInvalidError

SESSION_STATE_KEY = "cicada_session"
"""中间件把 ``VerifiedSession`` 放在 ``scope["state"]`` 的这个键下。"""
DEVICE_STATE_KEY = "cicada_device"
"""带设备令牌的请求：中间件把 ``VerifiedDevice`` 放在 ``scope["state"]`` 的这个键下。"""


def current_session(request: Request) -> VerifiedSession:
    """当前请求的会话。

    Raises:
        SessionInvalidError: 没有会话（说明路由被错误地放进了免会话名单），按 401 处理。
    """
    state = request.scope.get("state") or {}
    session = state.get(SESSION_STATE_KEY)
    if not isinstance(session, VerifiedSession):
        raise SessionInvalidError
    return session


def current_device(request: Request) -> VerifiedDevice | None:
    """发出请求的设备；用网页 Cookie 登录的请求为 None。"""
    state = request.scope.get("state") or {}
    device = state.get(DEVICE_STATE_KEY)
    return device if isinstance(device, VerifiedDevice) else None


def current_auth(request: Request) -> VerifiedSession | VerifiedDevice:
    """当前请求的登录方式：网页会话或设备令牌。

    Raises:
        SessionInvalidError: 两者都没有，按 401 处理。
    """
    device = current_device(request)
    if device is not None:
        return device
    return current_session(request)
