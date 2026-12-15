"""identity 的路由：``/auth/login``、``/auth/logout``、``/auth/me``（挂在 ``/api/v1`` 下）。"""

import ipaddress
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from cicada.identity.adapters.api.cookies import SessionCookie
from cicada.identity.adapters.api.deps import current_auth
from cicada.identity.adapters.api.schemas import LoginIn, LoginOut, LogoutIn, MeOut
from cicada.identity.app.devices import RevokeDevice, VerifiedDevice
from cicada.identity.app.login import Login, LoginCommand
from cicada.identity.app.logout import Logout, LogoutCommand
from cicada.identity.app.verify_session import VerifiedSession
from cicada.identity.domain.errors import LoginThrottledError
from cicada.platform.api import ApiResponse, error_response, ok

UNKNOWN_CLIENT_IP = "0.0.0.0"  # noqa: S104  拿不到客户端地址时的占位，不是监听地址

type TimezoneProvider = Callable[[], Awaitable[str]]


def client_ip(request: Request) -> str:
    """限流用的客户端 IP：uvicorn 按 ``--forwarded-allow-ips`` 解析过的 ``request.client.host``。"""
    host = request.client.host if request.client else None
    if not host:
        return UNKNOWN_CLIENT_IP
    try:
        return str(ipaddress.ip_address(host.split("%", 1)[0]))
    except ValueError:
        return UNKNOWN_CLIENT_IP


def _error_doc(description: str) -> dict[str, object]:
    return {"model": ApiResponse[None], "description": description}


def build_router(
    *,
    login: Login,
    logout: Logout,
    revoke_device: RevokeDevice,
    cookie: SessionCookie,
    timezone: TimezoneProvider,
) -> APIRouter:
    """创建 ``/auth`` 路由。"""
    router = APIRouter(prefix="/auth", tags=["auth"])

    @router.post(
        "/login",
        summary="登录（成功后通过 HttpOnly Cookie 下发会话）",
        response_model=ApiResponse[LoginOut],
        responses={
            400: _error_doc("INVALID_ARGUMENT：参数不正确（密码超过 256 个字符等）"),
            401: _error_doc("LOGIN_FAILED：密码不正确"),
            403: _error_doc("CSRF_CHECK_FAILED：请求来源校验失败"),
            409: _error_doc("PASSWORD_NOT_SET：还没有设置密码"),
            429: _error_doc("LOGIN_THROTTLED：尝试次数过多，响应带 Retry-After"),
        },
    )
    async def login_route(body: LoginIn, request: Request) -> JSONResponse:
        cmd = LoginCommand(
            password=body.password,
            client_ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        try:
            result = await login(cmd)
        except LoginThrottledError as err:
            return error_response(
                429,
                "LOGIN_THROTTLED",
                str(err),
                data=err.details,
                headers={"Retry-After": str(err.retry_after_seconds)},
            )
        session = result.session
        max_age = int((session.expires_at - session.issued_at).total_seconds())
        return ok(
            LoginOut(expires_at=result.expires_at),
            headers={"Set-Cookie": cookie.set_header(result.token, max_age)},
        )

    @router.post(
        "/logout",
        summary="退出登录（清除 Cookie 或撤销设备令牌；allDevices 为 true 时所有设备都退出）",
        response_model=ApiResponse[None],
        responses={
            401: _error_doc("UNAUTHENTICATED：未登录"),
            403: _error_doc("CSRF_CHECK_FAILED：请求来源校验失败"),
        },
    )
    async def logout_route(
        auth: Annotated[VerifiedSession | VerifiedDevice, Depends(current_auth)],
        body: LogoutIn | None = None,
    ) -> JSONResponse:
        await logout(LogoutCommand(all_devices=body is not None and body.all_devices))
        if isinstance(auth, VerifiedDevice):
            await revoke_device(auth.id)
            return ok(None)
        return ok(None, headers={"Set-Cookie": cookie.clear_header()})

    @router.get(
        "/me",
        summary="当前登录状态",
        response_model=ApiResponse[MeOut],
        responses={401: _error_doc("UNAUTHENTICATED：未登录或登录已失效")},
    )
    async def me_route(
        auth: Annotated[VerifiedSession | VerifiedDevice, Depends(current_auth)],
    ) -> JSONResponse:
        expires_at = auth.session.expires_at if isinstance(auth, VerifiedSession) else None
        return ok(MeOut(authenticated=True, expires_at=expires_at, timezone=await timezone()))

    return router
