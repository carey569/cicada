"""健康检查和系统状态路由（挂在 ``/api/v1`` 下）。

- ``GET /health/live``：进程存活，永远 OK；免登录。
- ``GET /health/ready``：数据库可用（``SELECT 1``，2 秒超时）且迁移版本等于代码 heads；免登录。
- ``GET /system/status``：「我」页面的系统状态；需要登录（由鉴权中间件保证）。
"""

import asyncio
import logging
import shutil
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from cicada.platform.api import ApiModel, ApiResponse, error_response, ok
from cicada.platform.clock import Clock
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.jobs import JobStore
from cicada.platform.migrations import database_heads, schema_status
from cicada.platform.settings_store import BACKUP_LAST_SUCCESS_KEY, SettingsStore
from cicada.platform.wakeup import is_worker_online

logger = logging.getLogger(__name__)

LIVE_PATH = "/api/v1/health/live"
READY_PATH = "/api/v1/health/ready"
HEALTH_PATHS = frozenset({LIVE_PATH, READY_PATH})
"""健康检查路径：免登录、不写访问日志。"""

_READY_TIMEOUT_SECONDS = 2.0


def app_version() -> str:
    """应用版本号。"""
    try:
        return version("cicada")
    except PackageNotFoundError:
        return "0.0.0"


class LiveOut(ApiModel):
    """存活检查结果。"""

    status: Literal["ok"] = "ok"


class ReadyOut(ApiModel):
    """就绪检查结果。"""

    status: Literal["ok", "unavailable"]
    database: Literal["ok", "error"] = Field(description="数据库能否连通")
    schema_version: Literal["ok", "ahead", "behind", "skipped", "unknown"] = Field(
        description="迁移版本：ok 与代码一致；ahead 数据库领先于代码（可服务）；behind 有未执行的迁移"
    )


class WorkerStatusOut(ApiModel):
    """worker 状态。"""

    online: bool


class JobsStatusOut(ApiModel):
    """任务队列状态。"""

    queued: int
    running: int
    failed: int
    oldest_queued_age_seconds: int


class StorageStatusOut(ApiModel):
    """存储状态。"""

    data_dir_bytes: int
    free_bytes: int


class VersionOut(ApiModel):
    """版本。"""

    app: str
    schema_version: str = Field(serialization_alias="schema", validation_alias="schema")


class SystemStatusOut(ApiModel):
    """系统状态。"""

    worker: WorkerStatusOut
    jobs: JobsStatusOut
    storage: StorageStatusOut
    last_backup_at: datetime | None
    version: VersionOut


@dataclass(frozen=True)
class HealthDeps:
    """健康检查需要的依赖。"""

    database: Database
    settings: Settings
    settings_store: SettingsStore
    clock: Clock


def _dir_size(root: Path) -> int:
    if not root.exists():
        return 0
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def _free_bytes(root: Path) -> int:
    target = root if root.exists() else root.parent
    try:
        return int(shutil.disk_usage(target).free)
    except OSError:
        return 0


async def _check_ready(deps: HealthDeps) -> ReadyOut:
    database: Literal["ok", "error"] = "ok"
    schema: Literal["ok", "ahead", "behind", "skipped", "unknown"] = "skipped"
    try:
        async with asyncio.timeout(_READY_TIMEOUT_SECONDS):
            async with deps.database.session_factory() as session:
                await session.execute(text("SELECT 1"))
            if deps.settings.schema_check:
                status = await schema_status(deps.database, deps.settings.alembic_config)
                schema = status.state
    except (TimeoutError, OSError, SQLAlchemyError):
        logger.warning("就绪检查：数据库不可用", exc_info=True)
        database = "error"
        schema = "unknown" if deps.settings.schema_check else "skipped"
    healthy = database == "ok" and schema in ("ok", "ahead", "skipped")
    return ReadyOut(
        status="ok" if healthy else "unavailable", database=database, schema_version=schema
    )


def build_health_router(deps: HealthDeps) -> APIRouter:
    """健康检查和系统状态路由。"""
    router = APIRouter(tags=["health"])

    @router.get("/health/live", summary="存活检查", response_model=ApiResponse[LiveOut])
    async def live() -> JSONResponse:
        return ok(LiveOut())

    @router.get(
        "/health/ready",
        summary="就绪检查（数据库可用、迁移版本正确）",
        response_model=ApiResponse[ReadyOut],
        responses={503: {"model": ApiResponse[ReadyOut], "description": "暂不可用"}},
    )
    async def ready() -> JSONResponse:
        result = await _check_ready(deps)
        if result.status != "ok":
            return error_response(503, "UNAVAILABLE", data=result)
        return ok(result)

    @router.get("/system/status", summary="系统状态", response_model=ApiResponse[SystemStatusOut])
    async def system_status() -> JSONResponse:
        store = JobStore(deps.database.session_factory)
        now = deps.clock.now()
        counts = await store.counts()
        backup = await deps.settings_store.get(BACKUP_LAST_SUCCESS_KEY)
        last_backup_at = None
        if isinstance(backup, dict) and isinstance(backup.get("at"), str):
            last_backup_at = datetime.fromisoformat(str(backup["at"]))
        data_dir = deps.settings.data_dir
        heads = await database_heads(deps.database)
        return ok(
            SystemStatusOut(
                worker=WorkerStatusOut(
                    online=await is_worker_online(deps.database.session_factory)
                ),
                jobs=JobsStatusOut(
                    queued=counts["queued"],
                    running=counts["running"],
                    failed=counts["failed"],
                    oldest_queued_age_seconds=int(await store.oldest_queued_age(now)),
                ),
                storage=StorageStatusOut(
                    data_dir_bytes=await asyncio.to_thread(_dir_size, data_dir),
                    free_bytes=await asyncio.to_thread(_free_bytes, data_dir),
                ),
                last_backup_at=last_backup_at,
                version=VersionOut(app=app_version(), schema_version=",".join(sorted(heads))),
            )
        )

    return router
