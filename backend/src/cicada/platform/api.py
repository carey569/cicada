"""HTTP 接口的横切部分：统一响应体、分页、错误码登记、全局异常处理、RequestId 中间件、SSE 编码、
Idempotency-Key 请求头。

- 所有请求、响应模型继承 ``ApiModel``，JSON 字段为 camelCase。
- 成功：路由的 ``response_model`` 写 ``ApiResponse[XxxOut]``，返回 ``ok(XxxOut(...))``。
- 失败：抛领域异常（在 ``adapters/api/errors.py`` 登记错误码）或 ``ApiError``，由全局处理统一转换。
"""

import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated

from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from pydantic_core import to_jsonable_python
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cicada.platform.logging import bind_log_context, current_request_id

logger = logging.getLogger(__name__)

CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

REQUEST_ID_HEADER = "X-Request-Id"
IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"

COMMON_ERROR_CODES: Mapping[str, tuple[int, str]] = {
    "OK": (200, "成功"),
    "INVALID_ARGUMENT": (400, "参数不正确"),
    "UNAUTHENTICATED": (401, "未登录或登录已失效"),
    "PERMISSION_DENIED": (403, "没有权限"),
    "NOT_FOUND": (404, "资源不存在"),
    "CONFLICT": (409, "状态冲突"),
    "PAYLOAD_TOO_LARGE": (413, "请求内容过大"),
    "RATE_LIMITED": (429, "请求过于频繁，请稍后再试"),
    "INTERNAL": (500, "服务器内部错误"),
    "UNAVAILABLE": (503, "服务暂时不可用"),
}
"""通用错误码 → (HTTP 状态, 默认提示)，见后端架构规范第 5 节。"""

_HTTP_STATUS_TO_CODE: Mapping[int, str] = {
    400: "INVALID_ARGUMENT",
    401: "UNAUTHENTICATED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    405: "NOT_FOUND",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    429: "RATE_LIMITED",
    503: "UNAVAILABLE",
}


# ---------------------------------------------------------------------------
# 响应模型
# ---------------------------------------------------------------------------


class ApiModel(BaseModel):
    """所有接口请求、响应模型的基类：Python 里用 snake_case，JSON 里是 camelCase。"""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )


class ApiResponse[T](ApiModel):
    """统一响应体 ``{code, message, data, requestId}``。"""

    code: str = Field("OK", description="错误码；成功为 OK")
    message: str = Field("成功", description="给人看的说明")
    data: T | None = Field(None, description="业务数据；失败时为 null 或错误详情")
    request_id: str = Field(description="请求 ID，排查问题时提供")


class Page[T](ApiModel):
    """分页结果，作为 ``ApiResponse`` 的 ``data``。"""

    items: list[T]
    total: int = Field(description="总条数")
    page: int = Field(description="页码，从 1 开始")
    page_size: int = Field(description="每页条数")


class PageParams(ApiModel):
    """分页参数：``page`` 从 1 开始，``pageSize`` 默认 20、最大 100。"""

    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)

    @property
    def offset(self) -> int:
        """SQL 的 OFFSET。"""
        return (self.page - 1) * self.page_size

    @property
    def limit(self) -> int:
        """SQL 的 LIMIT。"""
        return self.page_size


def page_params(
    page: Annotated[int, Query(ge=1, description="页码，从 1 开始")] = 1,
    page_size: Annotated[
        int, Query(alias="pageSize", ge=1, le=100, description="每页条数，最大 100")
    ] = 20,
) -> PageParams:
    """FastAPI 依赖：读取查询参数 ``page``、``pageSize``（在 adapters/api 里用 ``Depends`` 注入）。"""
    return PageParams(page=page, page_size=page_size)


def _request_id() -> str:
    return current_request_id() or ""


def _envelope(code: str, message: str, data: object) -> dict[str, object]:
    return {
        "code": code,
        "message": message,
        "data": to_jsonable_python(data, by_alias=True),
        "requestId": _request_id(),
    }


def ok(
    data: object = None,
    *,
    status_code: int = 200,
    message: str = "成功",
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """成功响应。``data`` 可以是 ``ApiModel``、它们组成的列表或字典，按 camelCase 序列化。"""
    return JSONResponse(_envelope("OK", message, data), status_code=status_code, headers=headers)


def error_response(
    status_code: int,
    code: str,
    message: str | None = None,
    *,
    data: object = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """失败响应；中间件（如鉴权）拒绝请求时也用它，保证响应体格式统一。"""
    if message is None:
        message = COMMON_ERROR_CODES.get(code, (status_code, code))[1]
    return JSONResponse(_envelope(code, message, data), status_code=status_code, headers=headers)


# ---------------------------------------------------------------------------
# 错误码
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """可以直接带着错误码抛出的接口异常（适配器、中间件用；领域异常请登记到 ErrorRegistry）。"""

    def __init__(
        self, status_code: int, code: str, message: str | None = None, *, details: object = None
    ) -> None:
        if message is None:
            message = COMMON_ERROR_CODES.get(code, (status_code, code))[1]
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


@dataclass(frozen=True)
class ErrorCodeInfo:
    """一个错误码的汇总信息（``cicada error-codes`` 用）。"""

    code: str
    status: int
    sources: tuple[str, ...]
    """登记了这个错误码的异常类型（``模块.类名``）；通用错误码为 ``common``。"""


class ErrorRegistry:
    """汇总各领域登记的「异常类型 → (HTTP 状态, 错误码)」。"""

    def __init__(self) -> None:
        self._by_type: dict[type[Exception], tuple[int, str]] = {}
        self._codes: dict[str, int] = {
            code: status for code, (status, _) in COMMON_ERROR_CODES.items()
        }
        self._sources: dict[str, list[str]] = {code: ["common"] for code in COMMON_ERROR_CODES}

    def register(self, mapping: Mapping[type[Exception], tuple[int, str]]) -> None:
        """登记一批映射。

        Raises:
            ValueError: 错误码格式不对、同一错误码对应了不同的 HTTP 状态、
                同一异常类型登记了不同的错误码。
        """
        for exc_type, (status, code) in mapping.items():
            if not CODE_RE.fullmatch(code):
                raise ValueError(f"错误码格式不对: {code}")
            if code == "OK":
                raise ValueError("OK 不能用作错误码")
            if not 400 <= status <= 599:
                raise ValueError(f"错误码 {code} 的 HTTP 状态必须是 4xx/5xx: {status}")
            if self._codes.get(code, status) != status:
                raise ValueError(f"错误码 {code} 登记了两个不同的 HTTP 状态")
            existing = self._by_type.get(exc_type)
            if existing is not None and existing != (status, code):
                raise ValueError(f"异常 {exc_type.__name__} 登记了两个不同的错误码")
            self._by_type[exc_type] = (status, code)
            self._codes[code] = status
            source = f"{exc_type.__module__}.{exc_type.__qualname__}"
            if source not in self._sources.setdefault(code, []):
                self._sources[code].append(source)

    def lookup(self, exc: BaseException) -> tuple[int, str] | None:
        """查异常对应的 (HTTP 状态, 错误码)；子类可以继承父类的登记。"""
        for cls in type(exc).__mro__:
            if issubclass(cls, Exception) and cls in self._by_type:
                return self._by_type[cls]
        return None

    def exception_types(self) -> list[type[Exception]]:
        """已登记的全部异常类型。"""
        return list(self._by_type)

    def codes(self) -> list[ErrorCodeInfo]:
        """全部错误码，按错误码排序。"""
        return [
            ErrorCodeInfo(code=code, status=status, sources=tuple(self._sources.get(code, [])))
            for code, status in sorted(self._codes.items())
        ]


def _exception_response(exc: BaseException, registry: ErrorRegistry) -> JSONResponse:
    if isinstance(exc, ApiError):
        return error_response(exc.status_code, exc.code, exc.message, data=exc.details)
    found = registry.lookup(exc)
    if found is not None:
        status, code = found
        if status >= 500:
            logger.error("领域异常 %s", type(exc).__name__, exc_info=exc)
        return error_response(status, code, str(exc), data=getattr(exc, "details", None))
    logger.error("未处理的异常 %s", type(exc).__name__, exc_info=exc)
    return error_response(500, "INTERNAL")


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    code = _HTTP_STATUS_TO_CODE.get(exc.status_code, "INTERNAL")
    message = COMMON_ERROR_CODES[code][1]
    return error_response(exc.status_code, code, message, headers=exc.headers)


async def _validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    errors = [
        {
            "field": ".".join(str(part) for part in err.get("loc", ())),
            "message": str(err.get("msg", "")),
        }
        for err in exc.errors()
    ]
    return error_response(400, "INVALID_ARGUMENT", "参数不正确", data={"errors": errors})


class ErrorMiddleware:
    """兜底的异常转换中间件（纯 ASGI）。

    放在 RequestId 中间件之内、其它中间件之外：路由和中间件里抛出的已登记异常、``ApiError``、
    未登记的异常都在这里转成统一响应体；响应已经开始发送（如 SSE）时只能记日志并继续抛出。
    """

    def __init__(self, app: ASGIApp, *, registry: ErrorRegistry) -> None:
        self.app = app
        self.registry = registry

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """处理一次 ASGI 调用。"""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            if started:
                logger.exception("响应已开始发送后出错")
                raise
            response = _exception_response(exc, self.registry)
            await response(scope, receive, send)


def install_exception_handlers(app: FastAPI, registry: ErrorRegistry) -> None:
    """注册全局异常处理：HTTPException、参数校验错误、已登记异常、ApiError、其它异常。

    ``ErrorMiddleware`` 由调用方按中间件顺序另外添加（见 ``main.create_app``）。
    """

    async def _registered_handler(request: Request, exc: Exception) -> JSONResponse:
        return _exception_response(exc, registry)

    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(ApiError, _registered_handler)
    for exc_type in registry.exception_types():
        app.add_exception_handler(exc_type, _registered_handler)


# ---------------------------------------------------------------------------
# RequestId 与访问日志
# ---------------------------------------------------------------------------


def parse_request_id(value: str | None) -> str | None:
    """校验客户端传来的 request id：只接受 1–64 位的 ``[A-Za-z0-9_-]``。"""
    if value is not None and REQUEST_ID_RE.fullmatch(value):
        return value
    return None


access_logger = logging.getLogger("cicada.access")


class RequestIdMiddleware:
    """为每个请求绑定 request id、在响应头写回 ``X-Request-Id``，并写一条访问日志（纯 ASGI）。

    不用 Starlette 的 ``BaseHTTPMiddleware``：它对流式响应有额外缓冲和取消问题。
    """

    def __init__(self, app: ASGIApp, *, quiet_paths: Iterable[str] = ()) -> None:
        self.app = app
        self.quiet_paths = frozenset(quiet_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """处理一次 ASGI 调用。"""
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        raw = None
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                raw = value.decode("latin-1")
                break
        request_id = parse_request_id(raw) or uuid.uuid4().hex
        status_code = 500
        started_at = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                MutableHeaders(scope=message).append(REQUEST_ID_HEADER, request_id)
            await send(message)

        with bind_log_context(request_id=request_id):
            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                if scope["type"] == "http" and scope.get("path") not in self.quiet_paths:
                    route = scope.get("route")
                    access_logger.info(
                        "%s %s %s",
                        scope.get("method"),
                        getattr(route, "path", None) or scope.get("path"),
                        status_code,
                        extra={
                            "method": scope.get("method"),
                            "path": getattr(route, "path", None) or scope.get("path"),
                            "status": status_code,
                            "duration_ms": round((time.perf_counter() - started_at) * 1000, 1),
                        },
                    )


# ---------------------------------------------------------------------------
# SSE
# ---------------------------------------------------------------------------

_SSE_EVENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def encode_sse(event: str, data: BaseModel) -> bytes:
    """按 ``event: <name>\\ndata: <json>\\n\\n`` 编码一条 SSE 事件（data 为 camelCase JSON）。"""
    if not _SSE_EVENT_RE.fullmatch(event):
        raise ValueError(f"SSE 事件名不合法: {event!r}")
    payload = data.model_dump_json(by_alias=True)
    return f"event: {event}\ndata: {payload}\n\n".encode()


def encode_sse_comment(text: str = "ping") -> bytes:
    """SSE 注释行，用作保活。"""
    return f": {text.replace(chr(10), ' ')}\n\n".encode()


class SseError(ApiModel):
    """SSE ``error`` 事件的 data，字段与统一响应体一致。"""

    code: str
    message: str
    request_id: str


def sse_error(code: str, message: str | None = None) -> bytes:
    """编码一条 ``error`` 事件，``requestId`` 取当前上下文。"""
    if message is None:
        message = COMMON_ERROR_CODES.get(code, (500, code))[1]
    return encode_sse("error", SseError(code=code, message=message, request_id=_request_id()))


def sse_response(events: AsyncIterator[bytes]) -> StreamingResponse:
    """把已编码的事件流包装成 ``text/event-stream`` 响应（不套统一响应体）。"""
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Idempotency-Key
# ---------------------------------------------------------------------------


def _parse_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    if not _UUID_RE.fullmatch(value):
        raise ApiError(
            400,
            "INVALID_ARGUMENT",
            "Idempotency-Key 必须是 36 位 UUID",
            details={
                "errors": [{"field": "header.Idempotency-Key", "message": "必须是 36 位 UUID"}]
            },
        )
    return value.lower()


def idempotency_key_header(
    idempotency_key: Annotated[
        str | None,
        Header(alias=IDEMPOTENCY_KEY_HEADER, description="幂等键：36 位 UUID，重试时保持不变"),
    ] = None,
) -> str | None:
    """FastAPI 依赖：读取可选的 ``Idempotency-Key``，格式不对返回 400 ``INVALID_ARGUMENT``。

    幂等本身由各领域在业务事务里保证（如 records 表的唯一列），平台不建通用表。
    """
    return _parse_idempotency_key(idempotency_key)


def require_idempotency_key(
    idempotency_key: Annotated[
        str | None,
        Header(alias=IDEMPOTENCY_KEY_HEADER, description="幂等键：36 位 UUID，重试时保持不变"),
    ] = None,
) -> str:
    """FastAPI 依赖：同 ``idempotency_key_header``，但请求头必填。"""
    parsed = _parse_idempotency_key(idempotency_key)
    if parsed is None:
        raise ApiError(
            400,
            "INVALID_ARGUMENT",
            "缺少 Idempotency-Key 请求头",
            details={"errors": [{"field": "header.Idempotency-Key", "message": "必填"}]},
        )
    return parsed
