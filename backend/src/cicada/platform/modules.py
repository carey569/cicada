"""领域模块接口：各领域通过它把路由、任务处理器、截止时间来源、错误码等接入两个组合根。

每个领域在 ``cicada/<领域>/module.py`` 里提供一个 ``build(ctx: BuildContext) -> DomainModule``，
由集成者登记到 ``cicada/modules.py`` 的 ``MODULE_BUILDERS``。``bootstrap.build_runtime`` 按列表
顺序依次调用：先构建的模块导出的对象，后构建的模块可以通过 ``ctx.exports`` 取到（跨领域适配器用）。
说明文档见 ``docs/guides/2026-12-07-backend-module-integration.md``。
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from fastapi import APIRouter
from starlette.middleware import Middleware

from cicada.platform.clock import Clock
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.events import EventJobTrigger, EventLogWriter
from cicada.platform.files import FileStorage
from cicada.platform.jobs import JobHandler, JobQueueWriter
from cicada.platform.maintenance import MaintenanceStep
from cicada.platform.settings_store import SettingsStore
from cicada.platform.wakeup import CronEntry, DeadlineSource

if TYPE_CHECKING:
    from cicada.platform.llm.router import ModelRouter

type ProcessKind = Literal["api", "worker", "cli"]
type LifecycleHook = Callable[[], Awaitable[None]]


@dataclass(frozen=True)
class DomainModule:
    """一个领域交给组合根的全部内容。除 ``name`` 外都可以省略。

    Attributes:
        name: 模块名（通常就是领域名，如 ``records``），全局唯一；``exports`` 按它分组。
        routers: API 路由，统一挂在 ``/api/v1`` 下（路由里写 ``/records`` 这样的相对路径）。
        job_handlers: 本领域的任务处理器（``JobHandler.type`` 形如 ``records.process``）。
        deadline_sources: 接入 worker 唤醒循环的截止时间来源（如提醒到点）。
        cron_entries: 定时项（按用户时区的 cron 表达式，到点入队一个任务）。
        error_codes: 异常类型 → (HTTP 状态, 错误码)，即本领域 ``adapters/api/errors.py`` 的 ``ERROR_CODES``。
        exports: 对外导出的对象（通常是用例实例），其它模块的跨领域适配器、命令行按名字取用。
        middlewares: 仅 API 进程使用的 ASGI 中间件，位于 RequestId 中间件之内、路由之外；
            多个模块的中间件按模块顺序由外到内排列。
        maintenance_steps: 追加到每日维护任务的清理步骤。
        on_startup: 进程启动时依次调用（API 在 lifespan 开始时，worker 在主循环开始前，命令行在执行前）。
        on_shutdown: 进程退出时按模块逆序调用。
    """

    name: str
    routers: Sequence[APIRouter] = ()
    job_handlers: Sequence[JobHandler] = ()
    event_triggers: Sequence[EventJobTrigger] = ()
    deadline_sources: Sequence[DeadlineSource] = ()
    cron_entries: Sequence[CronEntry] = ()
    error_codes: Mapping[type[Exception], tuple[int, str]] = field(default_factory=dict)
    exports: Mapping[str, object] = field(default_factory=dict)
    middlewares: Sequence[Middleware] = ()
    maintenance_steps: Sequence[MaintenanceStep] = ()
    on_startup: Sequence[LifecycleHook] = ()
    on_shutdown: Sequence[LifecycleHook] = ()


class MissingExportError(LookupError):
    """要取的导出对象不存在（模块没有登记、还没构建，或者没有导出这个名字）。"""


class ExportRegistry:
    """按「模块名 + 导出名」存取各模块导出的对象。"""

    def __init__(self) -> None:
        self._exports: dict[str, dict[str, object]] = {}

    def add(self, module: str, exports: Mapping[str, object]) -> None:
        """登记一个模块的导出（模块名重复时报错）。"""
        if module in self._exports:
            raise ValueError(f"模块 {module} 的导出重复登记")
        self._exports[module] = dict(exports)

    def modules(self) -> list[str]:
        """已登记的模块名（按构建顺序）。"""
        return list(self._exports)

    def get(self, module: str, name: str) -> object | None:
        """取一个导出对象；不存在时返回 None。"""
        return self._exports.get(module, {}).get(name)

    def require[T](self, module: str, name: str, expected: type[T]) -> T:
        """取一个导出对象并检查类型（``expected`` 是具体类，例如对方的用例类）。

        Raises:
            MissingExportError: 不存在。
            TypeError: 类型不符。
        """
        value = self.get(module, name)
        if value is None:
            raise MissingExportError(
                f"模块 {module!r} 没有导出 {name!r}；已构建的模块: {self.modules()}"
                "（被依赖的模块要排在 MODULE_BUILDERS 的前面）"
            )
        if not isinstance(value, expected):
            raise TypeError(
                f"{module}.{name} 的类型是 {type(value).__name__}，不是 {expected.__name__}"
            )
        return value

    def find(self, name: str) -> list[tuple[str, object]]:
        """在所有模块里按导出名查找，返回 [(模块名, 对象)]；命令行的扩展命令用它。"""
        return [(module, items[name]) for module, items in self._exports.items() if name in items]


@dataclass(frozen=True)
class BuildContext:
    """构建领域模块时可用的平台服务。

    Attributes:
        process: 当前是哪个进程：``api``、``worker`` 或 ``cli``。
        settings: 平台配置。领域自己的配置在 ``module.py`` 里另建 ``BaseSettings`` 子类读取。
        database: 数据库（``database.session_factory`` 交给本领域的 UnitOfWork）。
        clock: 时钟（实现各领域的 ``Clock`` 端口）。
        settings_store: ``settings`` 表读写。
        files: 文件存储。
        events: 自带事务的事件写入器（业务事务里请用 ``uow.events``）。
        jobs: 自带事务的入队器（业务事务里请用 ``uow.jobs``）。
        exports: 已构建模块的导出对象；跨领域适配器从这里取对方的用例。
        llm: 模型网关（``ModelRouter``）；只在单独测试某个模块时可能为 None。
    """

    process: ProcessKind
    settings: Settings
    database: Database
    clock: Clock
    settings_store: SettingsStore
    files: FileStorage
    events: EventLogWriter
    jobs: JobQueueWriter
    exports: ExportRegistry
    llm: "ModelRouter | None" = None


type ModuleBuilder = Callable[[BuildContext], DomainModule]
"""``cicada/<领域>/module.py`` 里的 ``build`` 函数。"""


# ---------------------------------------------------------------------------
# 命令行扩展：由对应模块导出，命令行按导出名查找（找不到就报错退出）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CommandReport:
    """命令行扩展的执行结果：``lines`` 逐行打印，``ok`` 为 False 时退出码为 1。"""

    ok: bool = True
    lines: Sequence[str] = ()


CLI_NOTIFY = "cli.notify"
"""``cicada notify``：给自己发一条推送（``data.kind = "ops"``），由 notifications 导出 ``OpsNotifier``。"""
CLI_SET_PASSWORD = "cli.set_password"  # noqa: S105  导出名，不是密码
"""``cicada set-password``：由 identity 导出 ``PasswordSetter``。"""
CLI_REINDEX = "cli.reindex"
"""``cicada reindex``：由 records 导出 ``Reindexer``。"""
CLI_CHECK_MODELS = "cli.check_models"
"""``cicada check-models``：由模型层导出 ``ModelChecker``。"""


@runtime_checkable
class OpsNotifier(Protocol):
    """``cli.notify`` 的签名。"""

    async def __call__(self, *, title: str, body: str) -> CommandReport:
        """发送运维通知。"""
        ...


@runtime_checkable
class PasswordSetter(Protocol):
    """``cli.set_password`` 的签名。"""

    async def __call__(self, *, password: str) -> CommandReport:
        """设置登录密码；密码不合规时抛出的异常消息会直接显示给用户。"""
        ...


@runtime_checkable
class Reindexer(Protocol):
    """``cli.reindex`` 的签名。"""

    async def __call__(self, *, batch_size: int, tokens_only: bool) -> CommandReport:
        """入队重建索引任务。"""
        ...


@runtime_checkable
class ModelChecker(Protocol):
    """``cli.check_models`` 的签名。"""

    async def __call__(self) -> CommandReport:
        """检查模型配置和连通性。"""
        ...
