"""iPhone 相册同步接口（iOS 相册同步设计 §3.2）。只接受设备令牌（由 identity 的中间件检查）。

| 接口 | 说明 |
|---|---|
| ``POST /photo-sync/lookup`` | ``{keys}`` → 服务器上已经有的 ``{known}`` |
| ``PUT /photo-sync/assets/{key}`` | 请求体是原图字节；201 新建，200 已存在或跳过 |

``PUT`` 的请求头：``X-Cicada-Taken-At``（拍摄时间，带时区的 RFC 3339）、``X-Cicada-File-Name``
（原文件名，UTF-8 百分号编码）、``X-Cicada-Backfill: 1``（补传的历史照片）。``Content-Type`` 不信任，
按文件头识别真实类型。
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Header, Path, Request, status
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, Field, TypeAdapter, ValidationError
from starlette.requests import ClientDisconnect

from cicada.platform.api import ApiError, ApiModel, ApiResponse, ok
from cicada.records.app.photo_sync import (
    LookupSyncedPhotos,
    SyncPhoto,
    SyncPhotoCommand,
    SyncPhotoResult,
)
from cicada.records.domain.errors import FileTooLargeError
from cicada.records.domain.photo_sync import KEY_PATTERN, MAX_LOOKUP_KEYS, SyncStatus

_AWARE: TypeAdapter[datetime] = TypeAdapter(AwareDatetime)
MAX_FILE_NAME_CHARS = 1024

KeyPath = Annotated[
    str,
    Path(
        pattern=KEY_PATTERN, description="照片 key：localIdentifier 的 sha256 前 32 个十六进制字符"
    ),
]


@dataclass(frozen=True)
class PhotoSyncRoutes:
    """路由用到的用例。"""

    lookup: LookupSyncedPhotos
    sync: SyncPhoto
    max_upload_bytes: int


class LookupIn(ApiModel):
    """查询哪些照片已经同步过。"""

    keys: list[str] = Field(max_length=MAX_LOOKUP_KEYS, description="照片 key，最多 500 个")


class LookupOut(ApiModel):
    """服务器上已经有的照片 key（含在 Cicada 里删掉的）。"""

    known: list[str]


class SyncPhotoOut(ApiModel):
    """一次上传的结果。"""

    status: Literal["created", "exists", "skipped"]
    record_id: str | None

    @classmethod
    def from_result(cls, result: SyncPhotoResult) -> "SyncPhotoOut":
        """用例结果 → 响应。"""
        return cls(
            status=result.status.value,
            record_id=str(result.record_id) if result.record_id is not None else None,
        )


def _invalid(field: str, message: str) -> ApiError:
    return ApiError(
        400, "INVALID_ARGUMENT", message, details={"errors": [{"field": field, "message": message}]}
    )


def _taken_at(raw: str | None) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    try:
        return _AWARE.validate_python(raw.strip())
    except ValidationError as err:
        raise _invalid("header.X-Cicada-Taken-At", "必须是带时区的 RFC 3339 时间") from err


def _file_name(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    if len(raw) > MAX_FILE_NAME_CHARS:
        raise _invalid("header.X-Cicada-File-Name", "文件名太长")
    return unquote(raw.strip(), errors="replace")


class _Body:
    """请求体：交给用例边收边存；用例没读完就有了结果时（照片已经有了），返回前把剩下的读完。

    服务器不读完请求体就回应时，前面的代理或手机可能把连接当成异常断开，App 收到的是
    网络错误而不是「已存在」，会一直重试。
    """

    def __init__(self, request: Request) -> None:
        self._request = request
        self._done = False

    async def chunks(self) -> AsyncIterator[bytes]:
        async for chunk in self._request.stream():
            if chunk:
                yield chunk
        self._done = True

    async def drain(self) -> None:
        if self._done:
            return
        try:
            async for _ in self._request.stream():
                pass
        except ClientDisconnect:
            pass
        self._done = True


def build_photo_sync_router(routes: PhotoSyncRoutes) -> APIRouter:
    """组装路由（用例由 ``module.py`` 创建后传入）。"""
    router = APIRouter(prefix="/photo-sync", tags=["photo-sync"])

    @router.post(
        "/lookup",
        summary="查询哪些照片服务器上已经有了",
        response_model=ApiResponse[LookupOut],
    )
    async def lookup(body: LookupIn) -> JSONResponse:
        return ok(LookupOut(known=await routes.lookup(body.keys)))

    @router.put(
        "/assets/{key}",
        summary="上传一张原图（请求体是图片字节）",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[SyncPhotoOut],
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/octet-stream": {"schema": {"type": "string"}}},
            }
        },
    )
    async def upload_asset(
        request: Request,
        key: KeyPath,
        taken_at: Annotated[str | None, Header(alias="X-Cicada-Taken-At")] = None,
        file_name: Annotated[str | None, Header(alias="X-Cicada-File-Name")] = None,
        backfill: Annotated[str | None, Header(alias="X-Cicada-Backfill")] = None,
    ) -> JSONResponse:
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > routes.max_upload_bytes:
            raise FileTooLargeError(routes.max_upload_bytes)
        body = _Body(request)
        try:
            result = await routes.sync(
                SyncPhotoCommand(
                    key=key,
                    stream=body.chunks(),
                    filename=_file_name(file_name),
                    taken_at=_taken_at(taken_at),
                    backfill=backfill == "1",
                )
            )
        finally:
            await body.drain()
        out = SyncPhotoOut.from_result(result)
        if result.status is SyncStatus.CREATED:
            return ok(out, status_code=status.HTTP_201_CREATED)
        return ok(out)

    return router
