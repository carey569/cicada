"""设备令牌的路由：``/devices``（挂在 ``/api/v1`` 下，iOS 相册同步设计 §3.1）。

| 接口 | 说明 |
|---|---|
| ``POST /devices`` | 用登录密码换设备令牌（免会话，和登录共用限流） |
| ``GET /devices`` | 有效的设备（网页「我」页） |
| ``DELETE /devices/{device_id}`` | 撤销 |
"""

from typing import Annotated

from fastapi import APIRouter, Path, Request, status
from fastapi.responses import JSONResponse

from cicada.identity.adapters.api.router import client_ip
from cicada.identity.adapters.api.schemas import (
    DeviceListOut,
    DeviceOut,
    IssuedDeviceOut,
    IssueDeviceIn,
)
from cicada.identity.app.devices import (
    DeviceView,
    IssueDeviceCommand,
    IssueDeviceToken,
    ListDevices,
    RevokeDevice,
)
from cicada.identity.domain.errors import LoginThrottledError
from cicada.platform.api import ApiResponse, error_response, ok

DEVICES_PATH = "/api/v1/devices"


def _out(device: DeviceView) -> DeviceOut:
    return DeviceOut(
        id=str(device.id),
        name=device.name,
        scope=device.scope.value,
        created_at=device.created_at,
        last_used_at=device.last_used_at,
    )


def build_devices_router(
    *, issue: IssueDeviceToken, list_devices: ListDevices, revoke: RevokeDevice
) -> APIRouter:
    """创建 ``/devices`` 路由。"""
    router = APIRouter(prefix="/devices", tags=["devices"])

    @router.post(
        "",
        summary="用登录密码换设备令牌（令牌只返回这一次）",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[IssuedDeviceOut],
    )
    async def issue_device(body: IssueDeviceIn, request: Request) -> JSONResponse:
        try:
            issued = await issue(
                IssueDeviceCommand(
                    password=body.password,
                    name=body.name,
                    client_ip=client_ip(request),
                    user_agent=request.headers.get("user-agent"),
                )
            )
        except LoginThrottledError as err:
            return error_response(
                429,
                "LOGIN_THROTTLED",
                str(err),
                data=err.details,
                headers={"Retry-After": str(err.retry_after_seconds)},
            )
        device = issued.device
        out = IssuedDeviceOut(
            id=str(device.id),
            name=device.name,
            scope=device.scope.value,
            created_at=device.created_at,
            last_used_at=device.last_used_at,
            token=issued.token,
        )
        return ok(out, status_code=status.HTTP_201_CREATED)

    @router.get("", summary="有效的设备", response_model=ApiResponse[DeviceListOut])
    async def list_route() -> JSONResponse:
        return ok(DeviceListOut(items=[_out(d) for d in await list_devices()]))

    @router.delete("/{device_id}", summary="撤销设备", response_model=ApiResponse[None])
    async def revoke_route(
        device_id: Annotated[int, Path(ge=1, description="设备 ID")],
    ) -> JSONResponse:
        await revoke(device_id)
        return ok(None)

    return router
