"""记录接口（总方案 §4.2 records 部分，详细设计 §10）。

| 接口 | 说明 |
|---|---|
| ``POST /records`` | 新建文字或链接记录；``Idempotency-Key`` 重放返回 200 + ``Idempotent-Replayed: true`` |
| ``POST /records/files`` | multipart 上传语音 / 图片 / 文件（``file``、``caption``、``capturedAt``、``takenAt``） |
| ``GET /records`` | 列表；带 ``q`` 时混合检索 |
| ``GET /records/{record_id}`` | 详情（正文分段） |
| ``PATCH /records/{record_id}`` | 改标题、标签 |
| ``DELETE /records/{record_id}`` | 软删除（一并取消还没触发的提醒） |
| ``POST /records/{record_id}/retry`` | 重试加工 |
| ``GET /records/{record_id}/file`` | 下载原文件（不套统一响应体） |
| ``GET /records/{record_id}/thumbnail`` | 图片的缩略图（长边 480 像素，不套统一响应体） |
| ``GET /records/{record_id}/preview`` | 图片的预览（长边 2048 像素的 JPEG，HEIC 原图在电脑浏览器上看这个；不套统一响应体） |
| ``POST /records/{record_id}/reminder-suggestions/{suggestion_id}/accept`` | 采纳提醒建议 |
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import AwareDatetime, TypeAdapter, ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile

from cicada.platform.api import ApiError, ApiResponse, idempotency_key_header, ok
from cicada.platform.security.downloads import file_download_response
from cicada.records.app.accept_suggestion import AcceptReminderSuggestion
from cicada.records.app.capture_text import CaptureText, CaptureTextCommand
from cicada.records.app.delete_record import DeleteRecord
from cicada.records.app.get_record import GetRecord, GetRecordQuery
from cicada.records.app.get_record_file import GetRecordFile
from cicada.records.app.get_thumbnail import GetRecordThumbnail
from cicada.records.app.list_records import ListRecords
from cicada.records.app.ports import RecordListQuery
from cicada.records.app.retry_processing import RetryProcessing
from cicada.records.app.search_records import SearchQuery, SearchRecords
from cicada.records.app.update_record import UpdateRecordCommand, UpdateRecordTags
from cicada.records.app.upload_file import UploadFile, UploadFileCommand
from cicada.records.domain.errors import FileTooLargeError, RecordContentImmutableError
from cicada.records.domain.model import ProcessingStatus, RecordKind

from .schemas import (
    CreateRecordIn,
    DeleteRecordOut,
    Kind,
    RecordDetailOut,
    RecordOut,
    RecordPageOut,
    SearchPageOut,
    Status,
    UpdateRecordIn,
)

REPLAYED_HEADER = "Idempotent-Replayed"
MULTIPART_OVERHEAD = 1024 * 1024
"""multipart 的边界和表单字段留的余量。"""
UPLOAD_CHUNK = 64 * 1024
MAX_CONTENT_LIMIT = 50_000

type RecordIdPath = Annotated[int, Path(ge=1, le=2**63 - 1, description="记录 ID")]
_AWARE = TypeAdapter(AwareDatetime)

UPLOAD_OPENAPI: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary", "description": "文件"},
                        "caption": {"type": "string", "description": "附言（可选）"},
                        "capturedAt": {
                            "type": "string",
                            "format": "date-time",
                            "description": "用户记下的时间（可选，带时区）",
                        },
                        "takenAt": {
                            "type": "string",
                            "format": "date-time",
                            "description": "照片的拍摄时间（可选，带时区；前端从 EXIF 读出）",
                        },
                    },
                }
            }
        },
    }
}


@dataclass(frozen=True)
class RecordsRoutes:
    """路由用到的用例。"""

    capture: CaptureText
    upload: UploadFile
    list_records: ListRecords
    search: SearchRecords
    get: GetRecord
    update: UpdateRecordTags
    delete: DeleteRecord
    retry: RetryProcessing
    get_file: GetRecordFile
    get_thumbnail: GetRecordThumbnail
    get_preview: GetRecordThumbnail
    accept_suggestion: AcceptReminderSuggestion
    max_upload_bytes: int


def _invalid(field: str, message: str) -> ApiError:
    return ApiError(
        400, "INVALID_ARGUMENT", message, details={"errors": [{"field": field, "message": message}]}
    )


def _created(record: RecordOut, replayed: bool) -> JSONResponse:
    if replayed:
        return ok(record, headers={REPLAYED_HEADER: "true"})
    return ok(record, status_code=status.HTTP_201_CREATED)


async def _chunks(upload: StarletteUploadFile) -> AsyncIterator[bytes]:
    while chunk := await upload.read(UPLOAD_CHUNK):
        yield chunk


THUMBNAIL_CACHE_CONTROL = "private, max-age=604800"
"""缩略图可以让浏览器缓存一周：记录的原文件不会变。"""


def _form_time(value: object, field: str) -> datetime | None:
    raw = _form_text(value, field)
    if not raw:
        return None
    try:
        return _AWARE.validate_python(raw)
    except ValidationError as err:
        raise _invalid(f"body.{field}", "必须是带时区的 RFC 3339 时间") from err


def _form_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid(field, f"{field} 必须是文字")
    return value


def build_router(routes: RecordsRoutes) -> APIRouter:
    """组装路由（用例由 ``module.py`` 创建后传入）。"""
    router = APIRouter(prefix="/records", tags=["records"])

    @router.post(
        "",
        summary="新建文字或链接记录",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[RecordOut],
    )
    async def create_record(
        body: CreateRecordIn,
        key: Annotated[str | None, Depends(idempotency_key_header)],
    ) -> JSONResponse:
        result = await routes.capture(
            CaptureTextCommand(text=body.text, captured_at=body.captured_at, idempotency_key=key)
        )
        return _created(RecordOut.from_view(result.record), result.replayed)

    @router.post(
        "/files",
        summary="上传语音、图片或文件，生成一条记录",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[RecordOut],
        openapi_extra=UPLOAD_OPENAPI,
    )
    async def upload_file(
        request: Request,
        key: Annotated[str | None, Depends(idempotency_key_header)],
    ) -> JSONResponse:
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > routes.max_upload_bytes + MULTIPART_OVERHEAD:
            raise FileTooLargeError(routes.max_upload_bytes)
        if not request.headers.get("content-type", "").startswith("multipart/form-data"):
            raise _invalid("body", "请用 multipart/form-data 上传")
        async with request.form(max_files=1, max_fields=10) as form:
            upload = form.get("file")
            if not isinstance(upload, StarletteUploadFile):
                raise _invalid("body.file", "缺少文件")
            caption = _form_text(form.get("caption"), "caption") or ""
            captured_at = _form_time(form.get("capturedAt"), "capturedAt")
            taken_at = _form_time(form.get("takenAt"), "takenAt")
            result = await routes.upload(
                UploadFileCommand(
                    stream=_chunks(upload),
                    filename=upload.filename,
                    caption=caption,
                    captured_at=captured_at,
                    idempotency_key=key,
                    taken_at=taken_at,
                )
            )
        return _created(RecordOut.from_view(result.record), result.replayed)

    @router.get(
        "",
        summary="记录列表；带 q 时混合检索",
        response_model=ApiResponse[RecordPageOut | SearchPageOut],
    )
    async def list_records(
        q: Annotated[
            str | None, Query(max_length=500, description="搜索词（关键词 + 语义）")
        ] = None,
        kind: Annotated[list[Kind] | None, Query(description="类型，可重复")] = None,
        tag: Annotated[list[str] | None, Query(description="标签，可重复，全部包含")] = None,
        since: Annotated[AwareDatetime | None, Query(description="记下时间不早于")] = None,
        until: Annotated[AwareDatetime | None, Query(description="记下时间早于")] = None,
        status_filter: Annotated[
            list[Status] | None,
            Query(alias="status", description="加工状态，可重复（只在不带 q 时可用）"),
        ] = None,
        page: Annotated[int, Query(ge=1, description="页码，从 1 开始")] = 1,
        page_size: Annotated[
            int, Query(alias="pageSize", ge=1, le=100, description="每页条数，最大 100")
        ] = 20,
    ) -> JSONResponse:
        kinds = tuple(RecordKind(k) for k in kind or ())
        tags = tuple(tag or ())
        statuses = tuple(ProcessingStatus(s) for s in status_filter or ())
        if q is not None and q.strip():
            if statuses:
                raise _invalid("query.status", "status 只能在不带 q 时使用")
            result = await routes.search(
                SearchQuery(
                    q=q,
                    kinds=kinds,
                    tags=tags,
                    since=since,
                    until=until,
                    page=page,
                    page_size=page_size,
                )
            )
            return ok(SearchPageOut.from_result(result))
        listed = await routes.list_records(
            RecordListQuery(
                kinds=kinds,
                tags=tags,
                since=since,
                until=until,
                statuses=statuses,
                page=page,
                page_size=page_size,
            )
        )
        return ok(RecordPageOut.from_result(listed))

    @router.get("/{record_id}", summary="记录详情", response_model=ApiResponse[RecordDetailOut])
    async def get_record(
        record_id: RecordIdPath,
        content_offset: Annotated[
            int, Query(alias="contentOffset", ge=0, description="正文起点（码点）")
        ] = 0,
        content_limit: Annotated[
            int,
            Query(alias="contentLimit", ge=1, le=MAX_CONTENT_LIMIT, description="最多返回多少字"),
        ] = 20_000,
    ) -> JSONResponse:
        detail = await routes.get(
            GetRecordQuery(
                record_id=record_id, content_offset=content_offset, content_limit=content_limit
            )
        )
        return ok(RecordDetailOut.from_detail(detail))

    @router.patch("/{record_id}", summary="修改标题、标签", response_model=ApiResponse[RecordOut])
    async def update_record(record_id: RecordIdPath, body: UpdateRecordIn) -> JSONResponse:
        immutable = body.immutable_fields()
        if immutable:
            raise RecordContentImmutableError(immutable)
        view = await routes.update(
            UpdateRecordCommand(record_id=record_id, title=body.title, tags=body.tags)
        )
        return ok(RecordOut.from_view(view))

    @router.delete(
        "/{record_id}",
        summary="删除记录（软删除，原文件保留 30 天）",
        response_model=ApiResponse[DeleteRecordOut],
    )
    async def delete_record(record_id: RecordIdPath) -> JSONResponse:
        result = await routes.delete(record_id)
        return ok(DeleteRecordOut.from_result(result))

    @router.post("/{record_id}/retry", summary="重试加工", response_model=ApiResponse[RecordOut])
    async def retry_record(record_id: RecordIdPath) -> JSONResponse:
        view = await routes.retry(record_id)
        return ok(RecordOut.from_view(view))

    @router.get(
        "/{record_id}/file",
        summary="下载原文件（直接返回文件内容，出错时返回统一响应体）",
        response_class=FileResponse,
    )
    async def download_file(record_id: RecordIdPath) -> FileResponse:
        found = await routes.get_file(record_id)
        return file_download_response(found.path, mime=found.mime, filename=found.name)

    @router.get(
        "/{record_id}/thumbnail",
        summary="图片的缩略图（长边 480 像素的 JPEG；出错时返回统一响应体）",
        response_class=FileResponse,
    )
    async def download_thumbnail(record_id: RecordIdPath) -> FileResponse:
        path = await routes.get_thumbnail(record_id)
        response = file_download_response(
            path, mime="image/jpeg", filename=f"thumbnail-{record_id}.jpg"
        )
        response.headers["Cache-Control"] = THUMBNAIL_CACHE_CONTROL
        return response

    @router.get(
        "/{record_id}/preview",
        summary="图片的预览（长边 2048 像素的 JPEG；出错时返回统一响应体）",
        response_class=FileResponse,
    )
    async def download_preview(record_id: RecordIdPath) -> FileResponse:
        path = await routes.get_preview(record_id)
        response = file_download_response(
            path, mime="image/jpeg", filename=f"preview-{record_id}.jpg"
        )
        response.headers["Cache-Control"] = THUMBNAIL_CACHE_CONTROL
        return response

    @router.post(
        "/{record_id}/reminder-suggestions/{suggestion_id}/accept",
        summary="采纳一条提醒建议（创建提醒并标记已采纳）",
        response_model=ApiResponse[RecordOut],
    )
    async def accept_suggestion(
        record_id: RecordIdPath,
        suggestion_id: Annotated[
            str, Path(min_length=1, max_length=64, pattern=r"^[0-9a-f]+$", description="建议 ID")
        ],
    ) -> JSONResponse:
        view = await routes.accept_suggestion(record_id, suggestion_id)
        return ok(RecordOut.from_view(view))

    return router
