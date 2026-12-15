"""会话与 CSRF 中间件（纯 ASGI，不用 ``BaseHTTPMiddleware``）。

通过 ``DomainModule.middlewares`` 注册，位于 RequestId 和兜底异常中间件之内，所以被拒绝的
响应也带 ``requestId``。处理顺序：

1. 写请求（非 GET / HEAD / OPTIONS）做 CSRF 检查，失败 → 403 ``CSRF_CHECK_FAILED``。
2. 免会话名单（只有登录、设备登录和两个健康检查）直接放行。
3. 设备接口（``/api/v1/photo-sync/``）只认设备令牌（``Authorization: Bearer``），不认 Cookie：
   令牌无效、已撤销或没有这个接口的权限 → 401 ``UNAUTHENTICATED``；成功 → 设备放进 ``scope["state"]``。
4. 其它**所有**路径（默认拒绝，不只是 ``/api/``）都要有效会话：
   没有 Cookie 或校验失败 → 401 ``UNAUTHENTICATED``（带了无效 Cookie 时同时清除它）；
   成功 → 会话放进 ``scope["state"]``，需要续期时在响应开始时追加 ``Set-Cookie``。
5. 所有响应没有 ``Cache-Control`` 时补上 ``no-store``（下游已设置的不覆盖，如文件下载）。

WebSocket 目前没有任何接口，一律拒绝；以后要加时在这里补上会话 + Origin 校验。
"""

import logging
from collections.abc import Collection, Mapping

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cicada.identity.adapters.api.cookies import SessionCookie
from cicada.identity.adapters.api.csrf import CsrfPolicy
from cicada.identity.adapters.api.deps import DEVICE_STATE_KEY, SESSION_STATE_KEY
from cicada.identity.adapters.api.devices import DEVICES_PATH
from cicada.identity.app.devices import VerifyDeviceToken
from cicada.identity.app.verify_session import VerifiedSession, VerifySession
from cicada.identity.domain.devices import DeviceScope
from cicada.identity.domain.errors import DeviceTokenInvalidError, SessionInvalidError
from cicada.platform.api import error_response
from cicada.platform.health import LIVE_PATH, READY_PATH

logger = logging.getLogger(__name__)

LOGIN_PATH = "/api/v1/auth/login"

SESSION_EXEMPT: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", LOGIN_PATH),
        ("POST", DEVICES_PATH),
        ("GET", LIVE_PATH),
        ("GET", READY_PATH),
    }
)
"""免会话名单：(方法, 路径)。只有登录本身（网页登录、设备登录）和健康检查。"""

DEVICE_PATHS: Mapping[str, DeviceScope] = {"/api/v1/photo-sync/": DeviceScope.PHOTO_SYNC}
"""只认设备令牌的路径前缀 → 需要的权限。其它路径带设备令牌时要求 ``app`` 权限，不带时认 Cookie。"""

CSRF_FAILED_MESSAGE = "请求来源校验失败，请刷新页面后重试"
WEBSOCKET_POLICY_VIOLATION = 1008


class SessionMiddleware:
    """全局鉴权与 CSRF 检查。"""

    def __init__(
        self,
        app: ASGIApp,
        *,
        verify: VerifySession,
        cookie: SessionCookie,
        csrf: CsrfPolicy,
        verify_device: VerifyDeviceToken | None = None,
        exempt: Collection[tuple[str, str]] = SESSION_EXEMPT,
        device_paths: Mapping[str, DeviceScope] = DEVICE_PATHS,
    ) -> None:
        self.app = app
        self.verify = verify
        self.cookie = cookie
        self.csrf = csrf
        self.verify_device = verify_device
        self.exempt = frozenset(exempt)
        self.device_paths = dict(device_paths)

    def _device_scope(self, path: str) -> DeviceScope | None:
        for prefix, scope in self.device_paths.items():
            if path.startswith(prefix):
                return scope
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """处理一次 ASGI 调用。"""
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": WEBSOCKET_POLICY_VIOLATION})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope["method"]).upper()
        path = str(scope["path"])
        headers = Headers(scope=scope)
        verified: VerifiedSession | None = None

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                if "cache-control" not in response_headers:
                    response_headers.append("Cache-Control", "no-store")
                if verified is not None and verified.renewed_token is not None:
                    already_set = any(
                        self.cookie.is_set_by(value)
                        for value in response_headers.getlist("set-cookie")
                    )
                    if not already_set:
                        session = verified.session
                        max_age = int((session.expires_at - session.issued_at).total_seconds())
                        response_headers.append(
                            "Set-Cookie", self.cookie.set_header(verified.renewed_token, max_age)
                        )
            await send(message)

        reason = self.csrf.check(method, headers)
        if reason is not None:
            logger.warning("CSRF 检查失败：%s %s（%s）", method, path, reason)
            response = error_response(403, "CSRF_CHECK_FAILED", CSRF_FAILED_MESSAGE)
            await response(scope, receive, send_wrapper)
            return

        if (method, path) in self.exempt:
            await self.app(scope, receive, send_wrapper)
            return

        device_scope = self._device_scope(path)
        bearer = _bearer_token(headers)
        if device_scope is not None or bearer is not None:
            required = device_scope or DeviceScope.APP
            if bearer is None or self.verify_device is None:
                await error_response(401, "UNAUTHENTICATED")(scope, receive, send_wrapper)
                return
            try:
                device = await self.verify_device(bearer, required)
            except DeviceTokenInvalidError as err:
                response = error_response(401, "UNAUTHENTICATED", str(err))
                await response(scope, receive, send_wrapper)
                return
            _set_state(scope, DEVICE_STATE_KEY, device)
            await self.app(scope, receive, send_wrapper)
            return

        token = self.cookie.read(HTTPConnection(scope).cookies)
        if token is None:
            await error_response(401, "UNAUTHENTICATED")(scope, receive, send_wrapper)
            return
        try:
            verified = await self.verify(token)
        except SessionInvalidError:
            response = error_response(
                401, "UNAUTHENTICATED", headers={"Set-Cookie": self.cookie.clear_header()}
            )
            await response(scope, receive, send_wrapper)
            return

        _set_state(scope, SESSION_STATE_KEY, verified)
        await self.app(scope, receive, send_wrapper)


def _set_state(scope: Scope, key: str, value: object) -> None:
    """在请求 state 里放登录信息。

    复制一份再放，不改传进来的字典：有的服务器（如测试用的 asgi-lifespan）让所有请求共用同一个
    lifespan state 字典，直接改会让上一个请求的登录信息留给下一个请求。
    """
    scope["state"] = {**scope.get("state", {}), key: value}


def _bearer_token(headers: Headers) -> str | None:
    """``Authorization: Bearer <令牌>`` 里的令牌；没有或格式不对时为 None。"""
    scheme, _, token = headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return None
    return token
