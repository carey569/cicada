"""模块组装：导出注册表、构建顺序、错误码 / 任务 / 来源汇总、生命周期钩子。"""

from datetime import datetime

import pytest
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from cicada.bootstrap import build_runtime
from cicada.platform.api import ok
from cicada.platform.config import Settings
from cicada.platform.jobs import JobContext, JobHandler
from cicada.platform.maintenance import MaintenanceResult
from cicada.platform.modules import (
    BuildContext,
    CommandReport,
    DomainModule,
    ExportRegistry,
    MissingExportError,
    OpsNotifier,
)
from cicada.platform.wakeup import CronEntry
from tests.conftest import ClientFactory


class SendNotification:
    """模拟 notifications 的用例。"""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def __call__(self, title: str) -> int:
        self.sent.append(title)
        return 1


class FireSource:
    name = "reminders"

    async def run_due(self, now: datetime) -> None:
        return None

    async def next_deadline(self) -> datetime | None:
        return None


def test_export_registry() -> None:
    registry = ExportRegistry()
    use_case = SendNotification()
    registry.add("notifications", {"send_notification": use_case})
    assert registry.require("notifications", "send_notification", SendNotification) is use_case
    assert registry.get("notifications", "nope") is None
    with pytest.raises(MissingExportError, match="排在"):
        registry.require("reminders", "x", object)
    with pytest.raises(TypeError):
        registry.require("notifications", "send_notification", str)
    with pytest.raises(ValueError, match="重复"):
        registry.add("notifications", {})
    assert registry.find("send_notification") == [("notifications", use_case)]


async def test_build_runtime_assembles_modules(settings: Settings) -> None:
    events: list[str] = []
    seen_exports: list[object] = []

    async def run(ctx: JobContext) -> None:
        return None

    async def step() -> MaintenanceResult:
        return MaintenanceResult("notifications_cleanup")

    def build_notifications(ctx: BuildContext) -> DomainModule:
        assert ctx.process == "cli"
        assert ctx.llm is not None

        async def startup() -> None:
            events.append("notifications.start")

        async def shutdown() -> None:
            events.append("notifications.stop")

        return DomainModule(
            name="notifications",
            exports={"send_notification": SendNotification()},
            error_codes={LookupError: (404, "PUSH_SUBSCRIPTION_NOT_FOUND")},
            job_handlers=[JobHandler(type="notifications.cleanup", run=run)],
            maintenance_steps=[step],
            on_startup=[startup],
            on_shutdown=[shutdown],
        )

    def build_reminders(ctx: BuildContext) -> DomainModule:
        # 跨领域适配器在构建时取先构建的模块导出的用例
        seen_exports.append(
            ctx.exports.require("notifications", "send_notification", SendNotification)
        )

        async def startup() -> None:
            events.append("reminders.start")

        async def shutdown() -> None:
            events.append("reminders.stop")

        return DomainModule(
            name="reminders",
            deadline_sources=[FireSource()],
            cron_entries=[CronEntry("reminders.digest", "0 9 * * 1", "reminders.digest")],
            on_startup=[startup],
            on_shutdown=[shutdown],
        )

    runtime = build_runtime(
        settings, process="cli", builders=[build_notifications, build_reminders]
    )
    assert [m.name for m in runtime.modules] == ["platform", "notifications", "reminders"]
    assert len(seen_exports) == 1
    assert runtime.errors.lookup(KeyError()) == (404, "PUSH_SUBSCRIPTION_NOT_FOUND")
    assert set(runtime.job_handlers().types()) == {"platform.maintenance", "notifications.cleanup"}
    assert [s.name for s in runtime.deadline_sources()] == ["reminders"]
    assert [e.name for e in runtime.cron_entries()] == ["platform.maintenance", "reminders.digest"]
    assert runtime.exports.get("platform", "maintenance") is runtime.maintenance
    await runtime.startup()
    results = await runtime.maintenance.run()
    await runtime.shutdown()
    assert events == [
        "notifications.start",
        "reminders.start",
        "reminders.stop",
        "notifications.stop",
    ]
    assert "notifications_cleanup" in [r.name for r in results]


def test_build_order_matters(settings: Settings) -> None:
    def build_reminders(ctx: BuildContext) -> DomainModule:
        ctx.exports.require("notifications", "send_notification", SendNotification)
        return DomainModule(name="reminders")

    with pytest.raises(MissingExportError):
        build_runtime(settings, process="cli", builders=[build_reminders])


def test_duplicate_module_names_rejected(settings: Settings) -> None:
    def build(ctx: BuildContext) -> DomainModule:
        return DomainModule(name="records")

    with pytest.raises(ValueError, match="模块名重复"):
        build_runtime(settings, process="cli", builders=[build, build])


def test_conflicting_error_codes_rejected(settings: Settings) -> None:
    def build_a(ctx: BuildContext) -> DomainModule:
        return DomainModule(name="a", error_codes={KeyError: (404, "SAME_CODE")})

    def build_b(ctx: BuildContext) -> DomainModule:
        return DomainModule(name="b", error_codes={ValueError: (409, "SAME_CODE")})

    with pytest.raises(ValueError, match="两个不同的 HTTP 状态"):
        build_runtime(settings, process="cli", builders=[build_a, build_b])


def test_duplicate_job_types_rejected(settings: Settings) -> None:
    async def run(ctx: JobContext) -> None:
        return None

    def build(ctx: BuildContext) -> DomainModule:
        return DomainModule(
            name=f"m{id(ctx)}", job_handlers=[JobHandler(type="platform.maintenance", run=run)]
        )

    runtime = build_runtime(settings, process="cli", builders=[build])
    with pytest.raises(ValueError, match="重复登记"):
        runtime.job_handlers()


async def test_module_routes_are_mounted_under_api_v1(client_factory: ClientFactory) -> None:
    def build(ctx: BuildContext) -> DomainModule:
        router = APIRouter(prefix="/widgets")

        @router.get("")
        async def list_widgets() -> JSONResponse:
            return ok([])

        return DomainModule(name="widgets", routers=[router])

    async with client_factory([build]) as client:
        response = await client.get("/api/v1/widgets")
    assert response.json()["data"] == []


def test_cli_protocols_are_runtime_checkable() -> None:
    class Notifier:
        async def __call__(self, *, title: str, body: str) -> CommandReport:
            return CommandReport(lines=[title])

    assert isinstance(Notifier(), OpsNotifier)
    assert not isinstance(object(), OpsNotifier)
