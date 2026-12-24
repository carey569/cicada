"""两个组合根（API、worker）和命令行共用的组装代码。

按顺序构建：平台服务 → 平台自己的模块（健康检查、每日维护）→ ``cicada/modules.py`` 里登记的
各领域模块（后构建的可以用先构建的导出）→ 汇总错误码、任务处理器、截止时间来源、定时项。
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from fastapi import APIRouter
from starlette.middleware import Middleware

from cicada.modules import MODULE_BUILDERS
from cicada.platform.api import ErrorRegistry
from cicada.platform.clock import Clock, SystemClock
from cicada.platform.config import Settings
from cicada.platform.db import Database, bind_event_triggers
from cicada.platform.events import EventLogWriter, EventTriggerRegistry
from cicada.platform.files import FileStorage
from cicada.platform.health import HealthDeps, build_health_router
from cicada.platform.jobs import JobHandlerRegistry, JobQueueWriter
from cicada.platform.llm.router import ModelRouter, load_model_router
from cicada.platform.maintenance import MAINTENANCE_CRON, Maintenance
from cicada.platform.migrations import check_schema_version
from cicada.platform.modules import (
    BuildContext,
    DomainModule,
    ExportRegistry,
    ModuleBuilder,
    ProcessKind,
)
from cicada.platform.settings_store import SettingsStore
from cicada.platform.wakeup import CronEntry, DeadlineSource

logger = logging.getLogger(__name__)

PLATFORM_MODULE = "platform"


@dataclass
class Runtime:
    """一个进程里组装好的全部对象。"""

    process: ProcessKind
    settings: Settings
    clock: Clock
    database: Database
    settings_store: SettingsStore
    files: FileStorage
    exports: ExportRegistry
    errors: ErrorRegistry
    maintenance: Maintenance
    modules: list[DomainModule] = field(default_factory=list)
    llm: "ModelRouter | None" = None
    _started: bool = False

    def routers(self) -> list[APIRouter]:
        """全部模块的路由（按模块顺序）。"""
        return [router for module in self.modules for router in module.routers]

    def middlewares(self) -> list[Middleware]:
        """全部模块的中间件（按模块顺序，由外到内）。"""
        return [mw for module in self.modules for mw in module.middlewares]

    def job_handlers(self) -> JobHandlerRegistry:
        """全部模块的任务处理器（类型重复时报错）。"""
        return JobHandlerRegistry(h for module in self.modules for h in module.job_handlers)

    def deadline_sources(self) -> list[DeadlineSource]:
        """各领域提供的截止时间来源（不含平台自带的 jobs、cron）。"""
        return [s for module in self.modules for s in module.deadline_sources]

    def cron_entries(self) -> list[CronEntry]:
        """全部模块的定时项。"""
        return [e for module in self.modules for e in module.cron_entries]

    async def startup(self) -> None:
        """检查数据库版本（API、worker），再依次调用各模块的 ``on_startup``。"""
        if self.settings.schema_check and self.process != "cli":
            await check_schema_version(self.database, self.settings.alembic_config)
        self._started = True
        for module in self.modules:
            for hook in module.on_startup:
                await hook()

    async def shutdown(self) -> None:
        """按模块逆序调用 ``on_shutdown``，最后关闭连接池。"""
        if self._started:
            for module in reversed(self.modules):
                for hook in reversed(module.on_shutdown):
                    try:
                        await hook()
                    except Exception:
                        logger.exception("模块 %s 退出时清理出错", module.name)
        self._started = False
        if self.llm is not None:
            await self.llm.aclose()
        await self.database.dispose()


def _platform_module(ctx: BuildContext, maintenance: Maintenance) -> DomainModule:
    deps = HealthDeps(
        database=ctx.database,
        settings=ctx.settings,
        settings_store=ctx.settings_store,
        clock=ctx.clock,
    )

    async def _ensure_dirs() -> None:
        ctx.files.ensure_dirs()

    return DomainModule(
        name=PLATFORM_MODULE,
        routers=[build_health_router(deps)],
        job_handlers=[maintenance.job_handler()],
        cron_entries=[MAINTENANCE_CRON],
        exports={"maintenance": maintenance},
        on_startup=[_ensure_dirs],
    )


def build_runtime(
    settings: Settings,
    *,
    process: ProcessKind,
    builders: Sequence[ModuleBuilder] | None = None,
    clock: Clock | None = None,
    pool_size: int | None = None,
) -> Runtime:
    """组装一个进程需要的全部对象（不连接数据库，连接在第一次使用时建立）。

    Args:
        settings: 平台配置。
        process: ``api``、``worker`` 或 ``cli``；数据库连接的 ``application_name`` 为 ``cicada-<process>``。
        builders: 领域模块的构建函数；None 时用 ``cicada.modules.MODULE_BUILDERS``。
        clock: 时钟；None 时用系统时钟。
        pool_size: 连接池大小；None 时用配置。
    """
    if builders is None:
        builders = MODULE_BUILDERS
    clock = clock or SystemClock()
    database = Database(
        settings.database_url,
        pool_size=pool_size or settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        statement_timeout_ms=settings.db_statement_timeout_ms,
        application_name=f"cicada-{process}",
    )
    settings_store = SettingsStore(database.session_factory)
    files = FileStorage(settings.data_dir, database.session_factory)
    exports = ExportRegistry()
    maintenance = Maintenance(
        database.session_factory,
        files,
        clock=clock,
        file_pending_ttl=timedelta(hours=settings.file_pending_ttl_hours),
        events_retention_days=settings.events_retention_days,
    )
    llm = load_model_router(
        settings.models_config, session_factory=database.session_factory, clock=clock
    )
    event_triggers = EventTriggerRegistry()
    bind_event_triggers(database.session_factory, event_triggers, clock)
    ctx = BuildContext(
        process=process,
        settings=settings,
        database=database,
        clock=clock,
        settings_store=settings_store,
        files=files,
        events=EventLogWriter(database.session_factory, triggers=event_triggers, clock=clock),
        jobs=JobQueueWriter(database.session_factory),
        exports=exports,
        llm=llm,
    )
    modules: list[DomainModule] = []
    for build in [lambda c: _platform_module(c, maintenance), *builders]:
        module = build(ctx)
        if any(m.name == module.name for m in modules):
            raise ValueError(f"模块名重复: {module.name}")
        exports.add(module.name, module.exports)
        event_triggers.register_all(module.event_triggers)
        modules.append(module)
    errors = ErrorRegistry()
    for module in modules:
        errors.register(module.error_codes)
        maintenance.add_steps(module.maintenance_steps)
    return Runtime(
        process=process,
        settings=settings,
        clock=clock,
        database=database,
        settings_store=settings_store,
        files=files,
        exports=exports,
        errors=errors,
        maintenance=maintenance,
        modules=modules,
        llm=llm,
    )
