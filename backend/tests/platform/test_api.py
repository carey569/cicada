"""统一响应体、错误码登记、全局异常处理、RequestId、SSE、Idempotency-Key。"""

import json
from collections.abc import AsyncIterator
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Receive, Scope, Send

from cicada.platform.api import (
    ApiError,
    ApiModel,
    ApiResponse,
    ErrorRegistry,
    Page,
    PageParams,
    encode_sse,
    idempotency_key_header,
    ok,
    page_params,
    parse_request_id,
    sse_error,
    sse_response,
)
from cicada.platform.logging import bind_log_context
from cicada.platform.modules import BuildContext, DomainModule
from tests.conftest import ClientFactory

# ---------------------------------------------------------------------------
# 测试用的领域模块
# ---------------------------------------------------------------------------


class ThingNotFoundError(Exception):
    """测试用领域异常。"""

    def __init__(self, thing_id: str) -> None:
        super().__init__(f"东西 {thing_id} 不存在")
        self.details = {"thingId": thing_id}


class SpecialThingNotFoundError(ThingNotFoundError):
    """子类继承父类的登记。"""


class ThingOut(ApiModel):
    thing_id: str
    display_name: str


class CreateThingIn(ApiModel):
    display_name: str
    count: int


class GuardMiddleware:
    """模块提供的中间件：请求头带 x-deny 时抛已登记的异常。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (b"x-deny", b"1") in scope.get("headers", []):
            raise ThingNotFoundError("middleware")
        await self.app(scope, receive, send)


def build_things(ctx: BuildContext) -> DomainModule:
    router = APIRouter(prefix="/things", tags=["things"])

    @router.get("/{thing_id}", response_model=ApiResponse[ThingOut])
    async def get_thing(thing_id: str) -> JSONResponse:
        if thing_id == "missing":
            raise ThingNotFoundError(thing_id)
        if thing_id == "special":
            raise SpecialThingNotFoundError(thing_id)
        if thing_id == "boom":
            raise RuntimeError("内部细节不应外泄")
        if thing_id == "conflict":
            raise ApiError(409, "CONFLICT", "冲突了")
        return ok(ThingOut(thing_id=thing_id, display_name="小东西"))

    @router.post("", response_model=ApiResponse[ThingOut], status_code=201)
    async def create_thing(
        body: CreateThingIn,
        key: Annotated[str | None, Depends(idempotency_key_header)],
    ) -> JSONResponse:
        return ok(ThingOut(thing_id=key or "new", display_name=body.display_name), status_code=201)

    @router.get("", response_model=ApiResponse[Page[ThingOut]])
    async def list_things(params: Annotated[PageParams, Depends(page_params)]) -> JSONResponse:
        items = [ThingOut(thing_id=str(i), display_name=f"#{i}") for i in range(params.page_size)]
        return ok(Page(items=items, total=100, page=params.page, page_size=params.page_size))

    @router.get("/stream/events")
    async def stream() -> StreamingResponse:
        async def events() -> AsyncIterator[bytes]:
            yield encode_sse("text", ThingOut(thing_id="1", display_name="a"))
            yield sse_error("MODEL_UNAVAILABLE", "模型不可用")

        return sse_response(events())

    return DomainModule(
        name="things",
        routers=[router],
        error_codes={ThingNotFoundError: (404, "THING_NOT_FOUND")},
        middlewares=[Middleware(GuardMiddleware)],
    )


# ---------------------------------------------------------------------------
# 单元测试
# ---------------------------------------------------------------------------


def test_api_model_uses_camel_case() -> None:
    out = ThingOut(thing_id="1", display_name="x")
    assert out.model_dump() == {"thingId": "1", "displayName": "x"}
    assert ThingOut.model_validate({"thingId": "2", "displayName": "y"}).thing_id == "2"


def test_ok_wraps_data_with_request_id() -> None:
    with bind_log_context(request_id="req-1"):
        response = ok(ThingOut(thing_id="1", display_name="x"), status_code=201)
    assert response.status_code == 201
    assert json.loads(response.body) == {
        "code": "OK",
        "message": "成功",
        "data": {"thingId": "1", "displayName": "x"},
        "requestId": "req-1",
    }


def test_error_registry_rejects_bad_code_format() -> None:
    registry = ErrorRegistry()
    with pytest.raises(ValueError, match="格式"):
        registry.register({ThingNotFoundError: (404, "thing_not_found")})


def test_error_registry_rejects_code_with_two_statuses() -> None:
    registry = ErrorRegistry()
    registry.register({ThingNotFoundError: (404, "THING_NOT_FOUND")})
    with pytest.raises(ValueError, match="两个不同的 HTTP 状态"):
        registry.register({KeyError: (400, "THING_NOT_FOUND")})
    with pytest.raises(ValueError, match="两个不同的 HTTP 状态"):
        registry.register({KeyError: (400, "NOT_FOUND")})  # 通用错误码的状态也不能改


def test_error_registry_rejects_same_exception_two_codes() -> None:
    registry = ErrorRegistry()
    registry.register({ThingNotFoundError: (404, "THING_NOT_FOUND")})
    registry.register({ThingNotFoundError: (404, "THING_NOT_FOUND")})  # 重复登记同样的映射可以
    with pytest.raises(ValueError, match="两个不同的错误码"):
        registry.register({ThingNotFoundError: (404, "OTHER_NOT_FOUND")})


def test_error_registry_lookup_follows_mro_and_lists_codes() -> None:
    registry = ErrorRegistry()
    registry.register({ThingNotFoundError: (404, "THING_NOT_FOUND")})
    assert registry.lookup(SpecialThingNotFoundError("1")) == (404, "THING_NOT_FOUND")
    assert registry.lookup(RuntimeError()) is None
    codes = {info.code: info for info in registry.codes()}
    assert codes["THING_NOT_FOUND"].status == 404
    assert codes["THING_NOT_FOUND"].sources == (f"{__name__}.ThingNotFoundError",)
    assert codes["UNAVAILABLE"].status == 503
    assert "OK" in codes


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("abc-DEF_123", "abc-DEF_123"),
        ("a" * 64, "a" * 64),
        ("a" * 65, None),
        ("有中文", None),
        ("a b", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_request_id(raw: str | None, expected: str | None) -> None:
    assert parse_request_id(raw) == expected


def test_encode_sse() -> None:
    data = encode_sse("tool_start", ThingOut(thing_id="1", display_name="检索"))
    assert data == 'event: tool_start\ndata: {"thingId":"1","displayName":"检索"}\n\n'.encode()
    with pytest.raises(ValueError, match="事件名"):
        encode_sse("bad\nname", ThingOut(thing_id="1", display_name="x"))


def test_sse_error_carries_request_id() -> None:
    with bind_log_context(request_id="r-9"):
        data = sse_error("MODEL_UNAVAILABLE", "模型不可用").decode()
    assert data.startswith("event: error\ndata: ")
    payload = json.loads(data.removeprefix("event: error\ndata: ").strip())
    assert payload == {"code": "MODEL_UNAVAILABLE", "message": "模型不可用", "requestId": "r-9"}


def test_api_response_schema_is_camel_case() -> None:
    schema = ApiResponse[ThingOut].model_json_schema()
    assert set(schema["properties"]) == {"code", "message", "data", "requestId"}


class _Plain(BaseModel):
    value: int


def test_ok_serializes_lists_and_dicts() -> None:
    response = ok({"items": [ThingOut(thing_id="1", display_name="x")], "n": 1})
    assert json.loads(response.body)["data"] == {
        "items": [{"thingId": "1", "displayName": "x"}],
        "n": 1,
    }


# ---------------------------------------------------------------------------
# 接口测试（真实应用 + 测试库）
# ---------------------------------------------------------------------------


async def test_success_response_and_request_id_header(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        response = await client.get("/api/v1/things/7")
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == "OK"
    assert body["data"] == {"thingId": "7", "displayName": "小东西"}
    assert body["requestId"] == response.headers["x-request-id"]
    assert len(body["requestId"]) == 32


async def test_client_request_id_is_kept_when_valid(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        good = await client.get("/api/v1/things/1", headers={"X-Request-Id": "trace-123"})
        bad = await client.get("/api/v1/things/1", headers={"X-Request-Id": "bad id!"})
    assert good.headers["x-request-id"] == "trace-123"
    assert good.json()["requestId"] == "trace-123"
    assert bad.headers["x-request-id"] != "bad id!"
    assert bad.json()["requestId"] == bad.headers["x-request-id"]


async def test_registered_domain_error(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        response = await client.get("/api/v1/things/missing", headers={"X-Request-Id": "r1"})
        special = await client.get("/api/v1/things/special")
    assert response.status_code == 404
    assert response.json() == {
        "code": "THING_NOT_FOUND",
        "message": "东西 missing 不存在",
        "data": {"thingId": "missing"},
        "requestId": "r1",
    }
    assert special.status_code == 404
    assert special.json()["code"] == "THING_NOT_FOUND"


async def test_unregistered_error_is_internal_without_details(
    client_factory: ClientFactory, caplog: pytest.LogCaptureFixture
) -> None:
    async with client_factory([build_things]) as client:
        response = await client.get("/api/v1/things/boom")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "INTERNAL"
    assert body["message"] == "服务器内部错误"
    assert "内部细节" not in response.text
    assert body["requestId"] == response.headers["x-request-id"]
    assert any("RuntimeError" in r.getMessage() for r in caplog.records)


async def test_api_error_is_converted(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        response = await client.get("/api/v1/things/conflict")
    assert response.status_code == 409
    assert response.json()["code"] == "CONFLICT"
    assert response.json()["message"] == "冲突了"


async def test_validation_error(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        response = await client.post("/api/v1/things", json={"displayName": "x", "count": "多"})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "INVALID_ARGUMENT"
    assert body["message"] == "参数不正确"
    assert body["data"]["errors"][0]["field"] == "body.count"
    assert body["requestId"]


async def test_not_found_and_method_not_allowed(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        missing = await client.get("/api/v1/nothing-here")
        wrong_method = await client.delete("/api/v1/things/1")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"
    assert wrong_method.status_code == 405
    assert wrong_method.json()["code"] == "NOT_FOUND"


async def test_error_raised_in_module_middleware(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        response = await client.get("/api/v1/things/1", headers={"x-deny": "1"})
    assert response.status_code == 404
    assert response.json()["code"] == "THING_NOT_FOUND"
    assert response.json()["requestId"] == response.headers["x-request-id"]


async def test_idempotency_key_header(client_factory: ClientFactory) -> None:
    key = "123E4567-E89B-12D3-A456-426614174000"
    async with client_factory([build_things]) as client:
        valid = await client.post(
            "/api/v1/things",
            json={"displayName": "x", "count": 1},
            headers={"Idempotency-Key": key},
        )
        missing = await client.post("/api/v1/things", json={"displayName": "x", "count": 1})
        invalid = await client.post(
            "/api/v1/things",
            json={"displayName": "x", "count": 1},
            headers={"Idempotency-Key": "not-a-uuid"},
        )
    assert valid.status_code == 201
    assert valid.json()["data"]["thingId"] == key.lower()
    assert missing.json()["data"]["thingId"] == "new"
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "INVALID_ARGUMENT"


async def test_page_params(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        page = await client.get("/api/v1/things", params={"page": 2, "pageSize": 3})
        too_big = await client.get("/api/v1/things", params={"pageSize": 101})
    assert page.json()["data"]["page"] == 2
    assert page.json()["data"]["pageSize"] == 3
    assert len(page.json()["data"]["items"]) == 3
    assert too_big.status_code == 400


async def test_sse_stream_is_not_wrapped(client_factory: ClientFactory) -> None:
    async with client_factory([build_things]) as client:
        response = await client.get("/api/v1/things/stream/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-request-id"]
    assert response.text.startswith("event: text\n")
    assert "event: error\n" in response.text
    assert response.headers["x-request-id"] in response.text
