"""组合根：API 进程。

由 uvicorn 用工厂方式启动：``uvicorn cicada.main:create_app --factory``（``cicada serve`` 封装了它）。
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware import Middleware

from cicada.bootstrap import build_runtime
from cicada.platform.api import ErrorMiddleware, RequestIdMiddleware, install_exception_handlers
from cicada.platform.config import Settings
from cicada.platform.health import HEALTH_PATHS, app_version
from cicada.platform.logging import configure_logging
from cicada.platform.modules import ModuleBuilder

API_PREFIX = "/api/v1"


def create_app(
    settings: Settings | None = None, *, builders: Sequence[ModuleBuilder] | None = None
) -> FastAPI:
    """创建 API 应用。

    Args:
        settings: 平台配置；None 时从环境变量读取。
        builders: 领域模块构建函数；None 时用 ``cicada.modules.MODULE_BUILDERS``（测试可以传入自己的）。
    """
    if settings is None:
        settings = Settings()  # type: ignore[call-arg]  # 必填项从环境变量读取
    configure_logging(settings.log_level, settings.effective_log_format)
    runtime = build_runtime(settings, process="api", builders=builders)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            await runtime.startup()  # 数据库版本不是 heads 时拒绝启动
        except BaseException:
            await runtime.shutdown()
            raise
        try:
            yield
        finally:
            await runtime.shutdown()

    # 中间件由外到内：RequestId（含访问日志）→ 兜底异常转换 → 各模块的中间件（如鉴权）→ 路由
    middleware = [
        Middleware(RequestIdMiddleware, quiet_paths=HEALTH_PATHS),
        Middleware(ErrorMiddleware, registry=runtime.errors),
        *runtime.middlewares(),
    ]
    docs = settings.expose_api_docs
    app = FastAPI(
        title="Cicada",
        version=app_version(),
        lifespan=lifespan,
        middleware=middleware,
        docs_url="/api/docs" if docs else None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json" if docs else None,
    )
    app.state.runtime = runtime
    install_exception_handlers(app, runtime.errors)
    for router in runtime.routers():
        app.include_router(router, prefix=API_PREFIX)
    return app
