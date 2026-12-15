"""设备令牌的路由：``/devices``（挂在 ``/api/v1`` 下，iOS 相册同步设计 §3.1，原生 App 设计 §3）。

| 接口 | 说明 |
|---|---|
| ``POST /devices`` | 用登录密码换设备令牌（免会话，和登录共用限流） |
| ``GET /devices`` | 有效的设备（网页和 App 的「我」页）；``current`` 标出发请求的设备 |
| ``PATCH /devices/current`` | App 报告自己的「自动同步」开关（只接受设备令牌） |
| ``DELETE /devices/{device_id}`` | 撤销 |
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, status
from fastapi.responses import JSONResponse

from cicada.identity.adapters.api.deps import current_device
from cicada.identity.adapters.api.router import client_ip
from cicada.identity.adapters.api.schemas import (
    DeviceListOut,
    DeviceOut,
    DevicePatchIn,
    IssuedDeviceOut,
    IssueDeviceIn,
)
from cicada.identity.app.devices import (
    DeviceView,
    IssueDeviceCommand,
    IssueDeviceToken,
    ListDevices,
    RevokeDevice,
    SetPhotoSync,
    SetPhotoSyncCommand,
    VerifiedDevice,
)
from cicada.identity.domain.devices import DeviceScope
from cicada.identity.domain.errors import DeviceNotFoundError, LoginThrottledError
from cicada.platform.api import ApiResponse, error_response, ok

DEVICES_PATH = "/api/v1/devices"


def _out(device: DeviceView, *, current: bool = False) -> DeviceOut:
    return DeviceOut(
        id=str(device.id),
        name=device.name,
        scope=device.scope.value,
        created_at=device.created_at,
        last_used_at=device.last_used_at,
        photo_sync_enabled=device.photo_sync_enabled,
        photo_sync_seen_at=device.photo_sync_seen_at,
        current=current,
    )


def build_devices_router(
    *,
    issue: IssueDeviceToken,
    list_devices: ListDevices,
    revoke: RevokeDevice,
    set_photo_sync: SetPhotoSync,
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
                    scope=DeviceScope(body.scope),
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
        out = IssuedDeviceOut(**_out(issued.device).model_dump(), token=issued.token)
        return ok(out, status_code=status.HTTP_201_CREATED)

    @router.get("", summary="有效的设备", response_model=ApiResponse[DeviceListOut])
    async def list_route(
        device: Annotated[VerifiedDevice | None, Depends(current_device)],
    ) -> JSONResponse:
        current_id = device.id if device is not None else None
        items = [_out(d, current=d.id == current_id) for d in await list_devices()]
        return ok(DeviceListOut(items=items))

    @router.patch(
        "/current",
        summary="App 报告自己的「自动同步」开关（只接受设备令牌）",
        response_model=ApiResponse[DeviceOut],
    )
    async def patch_current_route(
        body: DevicePatchIn,
        device: Annotated[VerifiedDevice | None, Depends(current_device)],
    ) -> JSONResponse:
        if device is None:
            raise DeviceNotFoundError
        view = await set_photo_sync(SetPhotoSyncCommand(device.id, body.photo_sync_enabled))
        return ok(_out(view, current=True))

    @router.delete("/{device_id}", summary="撤销设备", response_model=ApiResponse[None])
    async def revoke_route(
        device_id: Annotated[int, Path(ge=1, description="设备 ID")],
    ) -> JSONResponse:
        await revoke(device_id)
        return ok(None)

    return router
