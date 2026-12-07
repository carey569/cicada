"""组合根：worker 进程。

「任务类型 → 处理器」来自各模块的 ``DomainModule.job_handlers``；截止时间来源有平台自带的
``JobsSource``、``CronSource``，以及各模块的 ``deadline_sources``（如提醒到点）。
"""

from collections.abc import Sequence
from datetime import timedelta

from cicada.bootstrap import build_runtime
from cicada.platform.clock import Clock
from cicada.platform.config import Settings
from cicada.platform.jobs import JobStore
from cicada.platform.logging import configure_logging
from cicada.platform.modules import ModuleBuilder
from cicada.platform.wakeup import (
    CronSource,
    DeadlineSource,
    JobExecutor,
    JobsSource,
    WakeupListener,
    Worker,
    make_worker_id,
)


def create_worker(
    settings: Settings | None = None,
    *,
    builders: Sequence[ModuleBuilder] | None = None,
    concurrency: int | None = None,
    clock: Clock | None = None,
) -> Worker:
    """创建 worker（调用 ``await worker.run()`` 运行，``worker.stop()`` 优雅退出）。

    Args:
        settings: 平台配置；None 时从环境变量读取。
        builders: 领域模块构建函数；None 时用 ``cicada.modules.MODULE_BUILDERS``。
        concurrency: 全局并发上限；None 时用 ``CICADA_WORKER_CONCURRENCY``。
        clock: 时钟；None 时用系统时钟。
    """
    if settings is None:
        settings = Settings()  # type: ignore[call-arg]  # 必填项从环境变量读取
    configure_logging(settings.log_level, settings.effective_log_format)
    concurrency = concurrency or settings.worker_concurrency
    runtime = build_runtime(
        settings, process="worker", builders=builders, clock=clock, pool_size=concurrency + 2
    )
    worker_id = make_worker_id()
    executor = JobExecutor(
        JobStore(runtime.database.session_factory),
        runtime.job_handlers(),
        worker_id=worker_id,
        concurrency=concurrency,
        clock=runtime.clock,
    )
    sources: list[DeadlineSource] = [
        JobsSource(executor),
        *runtime.deadline_sources(),
        CronSource(runtime.database.session_factory, runtime.cron_entries(), clock=runtime.clock),
    ]
    listener = WakeupListener(settings.asyncpg_dsn, worker_id=worker_id)
    return Worker(
        listener,
        sources,
        executor,
        clock=runtime.clock,
        shutdown_grace=timedelta(seconds=settings.worker_shutdown_grace_seconds),
        on_startup=[runtime.startup],
        on_shutdown=[runtime.shutdown],
    )
