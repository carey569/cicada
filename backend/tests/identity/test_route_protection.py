"""遍历应用的全部路由：除免会话名单外，没有登录一律 401（防止新接口忘了保护）。

装配的是 ``cicada.modules.MODULE_BUILDERS`` 里登记的全部模块（集成后自动覆盖所有领域），
再加上 identity 和一个各种方法、路径参数都有的示例模块，并打开 API 文档。
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

import httpx
from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse
from fastapi.routing import iter_route_contexts
from starlette.routing import WebSocketRoute

from cicada.identity.adapters.api.middleware import SESSION_EXEMPT
from cicada.modules import MODULE_BUILDERS
from cicada.platform.api import ApiModel, ok
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.modules import BuildContext, DomainModule, ModuleBuilder
from tests.conftest import TEST_PUBLIC_ORIGIN
from tests.fakes import FakeClock
from tests.identity.support import (
    CSRF_HEADERS,
    app_client,
    cookie_value,
    identity_builder,
    login_headers,
    set_password,
)

_PARAM_RE = re.compile(r"\{[^}]+\}")


class ThingIn(ApiModel):
    name: str


def build_sample(ctx: BuildContext) -> DomainModule:
    """各种方法、路径参数、请求体都有的示例路由。"""
    router = APIRouter(prefix="/samples")

    @router.get("")
    async def list_samples() -> JSONResponse:
        return ok([])

    @router.post("")
    async def create_sample(body: ThingIn) -> JSONResponse:
        return ok({"name": body.name}, status_code=201)

    @router.get("/{sample_id}")
    async def get_sample(sample_id: int) -> JSONResponse:
        return ok({"id": sample_id})

    @router.put("/{sample_id}")
    async def put_sample(sample_id: int, body: ThingIn) -> JSONResponse:
        return ok({"id": sample_id})

    @router.patch("/{sample_id}")
    async def patch_sample(sample_id: int, body: ThingIn) -> JSONResponse:
        return ok({"id": sample_id})

    @router.delete("/{sample_id}")
    async def delete_sample(sample_id: int) -> JSONResponse:
        return ok(None)

    @router.post("/{sample_id}/files/{name:path}")
    async def upload(sample_id: int, name: str) -> JSONResponse:
        return ok(None)

    return DomainModule(name="samples", routers=[router])


def _all_builders(clock: FakeClock) -> list[ModuleBuilder]:
    registered: Sequence[ModuleBuilder] = [
        b for b in MODULE_BUILDERS if getattr(b, "__module__", "") != "cicada.identity.module"
    ]
    # identity 放最前面：它的中间件在各模块中间件的最外层
    return [identity_builder(clock), *registered, build_sample]


@dataclass
class ProtectionReport:
    checked: list[tuple[str, str]] = field(default_factory=list)
    unprotected: list[str] = field(default_factory=list)
    exempt_seen: set[tuple[str, str]] = field(default_factory=set)


async def probe_all_routes(app: FastAPI, client: httpx.AsyncClient) -> ProtectionReport:
    """不带 Cookie（但带合法的 CSRF 头）逐个请求全部路由的全部方法。"""
    report = ProtectionReport()
    # FastAPI 的 include_router 会把子路由包成一层，用它公开的 iter_route_contexts 展开
    for context in iter_route_contexts(app.routes):
        assert not isinstance(context.original_route, WebSocketRoute), "中间件会拒绝 WebSocket"
        route_path = context.path
        assert route_path is not None
        path = _PARAM_RE.sub("1", route_path)
        for method in sorted(context.methods or ()):
            headers = {**CSRF_HEADERS, "Origin": TEST_PUBLIC_ORIGIN}
            response = await client.request(method, path, headers=headers)
            report.checked.append((method, route_path))
            if (method, route_path) in SESSION_EXEMPT:
                report.exempt_seen.add((method, route_path))
                assert response.status_code != 401, f"{method} {route_path} 应免登录"
            elif response.status_code != 401 or (
                method != "HEAD" and response.json()["code"] != "UNAUTHENTICATED"
            ):
                report.unprotected.append(f"{method} {route_path} -> {response.status_code}")
    return report


async def test_every_route_requires_session(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    with_docs = settings.model_copy(update={"expose_api_docs": True})
    async with app_client(with_docs, _all_builders(fake_clock)) as (app, client):
        report = await probe_all_routes(app, client)
    assert not report.unprotected, f"这些路由没有登录也能访问：{report.unprotected}"
    # 免会话名单里的每一项都对应真实存在的路由（名单没有过期）
    assert report.exempt_seen == set(SESSION_EXEMPT)
    paths = {path for _, path in report.checked}
    assert {
        "/api/docs",
        "/api/v1/openapi.json",
        "/api/v1/system/status",
        "/api/v1/auth/me",
        "/api/v1/auth/logout",
        "/api/v1/samples/{sample_id}/files/{name:path}",
    } <= paths
    assert len(report.checked) >= 15


async def test_probe_detects_unprotected_routes(settings: Settings, database: Database) -> None:
    """对照组：不装 identity 时，检查能发现没有保护的路由（证明上面的测试不是空跑）。"""
    async with app_client(settings, [build_sample]) as (app, client):
        report = await probe_all_routes(app, client)
    assert "GET /api/v1/samples/{sample_id} -> 200" in report.unprotected
    assert "GET /api/v1/system/status -> 200" in report.unprotected


async def test_sample_routes_work_when_logged_in(
    settings: Settings, database: Database, fake_clock: FakeClock
) -> None:
    async with app_client(settings, _all_builders(fake_clock)) as (app, client):
        await set_password(app)
        response = await client.post(
            "/api/v1/auth/login",
            json={"password": "correct horse battery staple"},
            headers=login_headers(),
        )
        assert cookie_value(response, "cicada_session")
        assert (await client.get("/api/v1/samples/7")).status_code == 200
        created = await client.post("/api/v1/samples", json={"name": "x"}, headers=CSRF_HEADERS)
        assert created.status_code == 201
        assert (await client.delete("/api/v1/samples/7", headers=CSRF_HEADERS)).status_code == 200
        # 写请求即使已登录也要带 CSRF 头
        assert (await client.delete("/api/v1/samples/7")).status_code == 403
        assert (await client.get("/api/v1/system/status")).status_code == 200
