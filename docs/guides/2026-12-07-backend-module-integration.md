# 后端领域模块接入指南

- 作者：Claude Code（平台层实现时编写）
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：评审中

平台层（`backend/src/cicada/platform/`）已经实现。各领域（identity、records、assistant、reminders、notifications）和模型层通过一个 `module.py` 接入两个组合根（API 的 `create_app()`、worker 的 `create_worker()`）和命令行，不用改 `main.py`、`worker.py`、`bootstrap.py`。本文说明怎么写 `module.py`、怎么登记路由 / 任务 / 截止时间来源 / 错误码、怎么写迁移和测试。设计依据见[平台层详细设计](../design/2026-12-07-platform-detailed-design.md)，分层规则见[后端架构规范](../standards/2026-12-07-backend-architecture.md)。文中路径相对 `backend/`。

## 1. 结论

1. 在 `src/cicada/<领域>/module.py` 里写 `build(ctx: BuildContext) -> DomainModule`：创建本领域的适配器和用例，把路由、任务处理器、截止时间来源、错误码、导出的用例放进 `DomainModule` 返回。
2. 集成者把它加进 `src/cicada/modules.py` 的 `MODULE_BUILDERS`，被依赖的模块排前面（notifications → reminders → records → assistant；identity 任意）。
3. 迁移放 `alembic/versions/`，本领域第一份迁移的 `down_revision = "0001_platform"`，并设分支标签；升级统一用 `cicada migrate`（即 `alembic upgrade heads`）。
4. 测试放 `tests/<领域>/`，用 `tests/conftest.py` 的 fixture；并行开发时用 `CICADA_TEST_MIGRATION_TARGETS` 只升级自己需要的迁移。

## 2. 接口

`src/cicada/platform/modules.py`：

```python
@dataclass(frozen=True)
class DomainModule:
    name: str                                                        # 模块名，全局唯一，如 "records"
    routers: Sequence[APIRouter] = ()                                # 挂在 /api/v1 下
    job_handlers: Sequence[JobHandler] = ()                          # 任务类型 → 处理器
    deadline_sources: Sequence[DeadlineSource] = ()                  # 接入 worker 唤醒循环
    cron_entries: Sequence[CronEntry] = ()                           # 定时项（到点入队一个任务）
    error_codes: Mapping[type[Exception], tuple[int, str]] = {}      # 即 adapters/api/errors.py 的 ERROR_CODES
    exports: Mapping[str, object] = {}                               # 给其它模块、命令行用的对象
    middlewares: Sequence[Middleware] = ()                           # 仅 API 进程，位于 RequestId 之内
    maintenance_steps: Sequence[MaintenanceStep] = ()                # 追加到每日维护
    on_startup: Sequence[LifecycleHook] = ()                         # async () -> None
    on_shutdown: Sequence[LifecycleHook] = ()

@dataclass(frozen=True)
class BuildContext:
    process: Literal["api", "worker", "cli"]
    settings: Settings
    database: Database               # database.session_factory 交给本领域的 UnitOfWork
    clock: Clock                     # 实现本领域的 Clock 端口（now() -> 带时区的 UTC）
    settings_store: SettingsStore
    files: FileStorage
    events: EventLogWriter           # 自带事务；业务事务里用 uow.events
    jobs: JobQueueWriter             # 自带事务；业务事务里用 uow.jobs
    exports: ExportRegistry          # 已构建模块的导出
    llm: object | None = None        # 模型网关；模型层接入后改为 ModelRouter | None
```

同一个 `build` 在 API、worker、命令行三种进程里都会被调用（`ctx.process` 区分）。`build` 只组装对象，不连数据库、不做网络请求；需要异步初始化的（例如首次生成密钥）放 `on_startup`。

## 3. 写一个 module.py

以 reminders 为例（示意，具体用例和端口以各领域文档为准）：

```python
# src/cicada/reminders/module.py
from datetime import timedelta

from cicada.platform.modules import BuildContext, DomainModule
from cicada.reminders.adapters.api.errors import ERROR_CODES
from cicada.reminders.adapters.api.router import build_router
from cicada.reminders.adapters.db.uow import RemindersUnitOfWork
from cicada.reminders.adapters.notifications import NotificationsNotifier
from cicada.reminders.adapters.worker import RemindersSource
from cicada.reminders.app.create_reminder import CreateReminder
from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.app.next_due_time import NextDueTime


def build(ctx: BuildContext) -> DomainModule:
    def uow() -> RemindersUnitOfWork:
        return RemindersUnitOfWork(ctx.database.session_factory)

    notifier = NotificationsNotifier(ctx.exports)          # 跨领域适配器，见第 5 节
    create = CreateReminder(uow, ctx.clock)
    fire_due = FireDueReminders(uow, notifier, ctx.clock)
    return DomainModule(
        name="reminders",
        routers=[build_router(create=create)],
        deadline_sources=[RemindersSource(fire_due, NextDueTime(uow))],
        error_codes=ERROR_CODES,
        exports={"create_reminder": create},
    )
```

要点：

- **配置**：平台配置用 `ctx.settings`。本领域自己的配置（如 `CICADA_RECORDS_*`）在 `module.py` 里另建 `BaseSettings` 子类读取，不往 `platform/config.py` 里加，避免并行开发时冲突：

  ```python
  class RecordsSettings(BaseSettings):
      model_config = SettingsConfigDict(env_prefix="CICADA_RECORDS_", env_file=".env", extra="ignore")
      max_text_chars: int = 50_000
  ```

- **UnitOfWork**：继承 `cicada.platform.db.SqlAlchemyUnitOfWork`，在 `_bind_repositories(session)` 里创建本领域仓储。`uow.events`、`uow.jobs` 已经挂好，和业务数据同一事务。用例在 `app/ports.py` 的 UoW 协议里声明 `events: EventLog`、`jobs: JobQueue` 即可。
- **ORM 模型**：继承 `cicada.platform.db.Base`，放 `adapters/db/models.py`。`alembic/env.py` 会自动导入所有 `*.db.models` 模块，不用改 env.py。
- **domain 和 app 不 import `cicada.platform`**（import-linter 会报错）。端口在本领域 `app/ports.py` 里用 `Protocol` 定义，平台的实现按结构匹配：`EventLog.append(type, subject_type, subject_id, data: Mapping[str, object] | None = None)`、`JobQueue.enqueue(type, payload, *, run_after=None, dedupe_key=None, priority=0, max_attempts=None) -> int | None`、`Clock.now() -> datetime`。

## 4. 登记各项内容

### 4.1 路由

- `APIRouter(prefix="/records", tags=["records"])`，组合根统一加 `/api/v1` 前缀。
- 成功返回 `ok(XxxOut(...))`（`cicada.platform.api.ok`），`response_model=ApiResponse[XxxOut]`；分页 `Page[XxxOut]` 配 `Depends(page_params)`；请求、响应模型继承 `ApiModel`（camelCase）。
- 失败直接抛本领域异常（登记了错误码），或者 `ApiError(status, code, message)`；不要自己拼错误响应。
- 需要幂等的创建接口：`key: Annotated[str | None, Depends(idempotency_key_header)]`（格式不对自动 400），幂等在本领域事务里用唯一列保证。
- SSE：`sse_response(events)`、`encode_sse(event, model)`、`sse_error(code, message)`。
- 用例对象在 `build` 里创建，通过闭包或 `Depends` 交给路由函数；`Depends` 只出现在 `adapters/api`。

### 4.2 错误码

`adapters/api/errors.py`：

```python
ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    RecordNotFoundError: (404, "RECORD_NOT_FOUND"),
    FileTooLargeError: (413, "FILE_TOO_LARGE"),          # 平台异常也可以由领域登记
}
```

- 错误码格式 `^[A-Z][A-Z0-9_]*$`，同一错误码只能对应一个 HTTP 状态（包括通用错误码，如 `CONFLICT` 必须是 409）；子类自动继承父类的登记。
- 领域异常的 `str(exc)` 会作为 `message` 返回给用户；有 `details` 属性时作为 `data` 返回。
- 未登记的异常一律 500 `INTERNAL`，堆栈只写日志。`uv run cicada error-codes` 打印汇总表。

### 4.3 任务处理器

```python
JobHandler(
    type="records.process",                               # <领域>.<动作>
    run=process_record_job,                               # async (JobContext) -> None
    concurrency=2,                                        # 本类型并发上限
    timeout=timedelta(minutes=30),
    max_attempts=None,                                    # None：用入队时的值（默认 5）
    on_final_failure=mark_record_failed,                  # async (JobContext, BaseException) -> None
)
```

- 正常返回即成功；抛 `RetryLater(timedelta)` 过一会儿再执行（不算失败次数）；抛 `PermanentJobError` 直接失败；其它异常按 10s、20s、40s… 退避重试，次数用完进入 `failed` 并调用 `on_final_failure`。
- `ctx.payload` 只有 ID 和少量参数；处理器自己去读最新数据，事务内不调用模型和外部 HTTP。
- 入队用 `uow.jobs.enqueue(...)`（与业务数据同一事务，提交时触发 NOTIFY 唤醒 worker）；`dedupe_key` 保证同类型同键只排一个。
- 同一任务类型只能登记一次，否则启动时报错。

### 4.4 截止时间来源

提醒到点这类「到某个时间点要做的事」实现 `DeadlineSource`（`cicada.platform.wakeup`）：

```python
class RemindersSource:
    name = "reminders"

    async def run_due(self, now: datetime) -> None: ...          # 处理掉所有已到期的事，否则主循环会立刻再醒
    async def next_deadline(self) -> datetime | None: ...        # 下一件事的时间，没有返回 None
```

worker 没事时阻塞等待，到最近的截止时间或收到 `cicada_wakeup` 通知才醒。你的表上要有唤醒触发器（复用平台迁移里的 `notify_wakeup()` 函数），数据变化时 worker 才会重算：

```sql
CREATE TRIGGER reminders_wakeup
  AFTER INSERT OR DELETE OR UPDATE OF next_fire_at, status ON reminders
  FOR EACH STATEMENT EXECUTE FUNCTION notify_wakeup();
```

`run_due` 抛异常时该来源按 5 秒起、翻倍、最长 5 分钟暂缓，不影响其它来源。不要新增轮询循环。

### 4.5 定时项

```python
CronEntry(name="evolution.daily_digest", schedule="0 21 * * *", job_type="evolution.daily_digest")
```

cron 表达式按 `user.timezone` 解释；到点入队 `job_type` 任务（同时要登记对应的 `JobHandler`）。停机错过时默认补跑一次（`catch_up=False` 关闭）。

### 4.6 导出与跨领域调用

被调用方在 `exports` 里导出用例实例；调用方的适配器在 `build` 时按名字取，类型用对方的用例类检查：

```python
# src/cicada/reminders/adapters/notifications.py（适配器可以 import 其它领域的用例类）
from cicada.notifications.app.send_notification import SendNotification
from cicada.platform.modules import ExportRegistry


class NotificationsNotifier:
    def __init__(self, exports: ExportRegistry) -> None:
        self._send = exports.require("notifications", "send_notification", SendNotification)
```

被依赖的模块必须先构建（在 `MODULE_BUILDERS` 里排前面），否则 `require` 报 `MissingExportError`。实在需要互相依赖时，在适配器方法里调用时再 `require`（注册表会一直保留）。

### 4.7 命令行扩展

`cicada notify`、`set-password`、`reindex`、`check-models` 由对应模块导出实现，命令行按导出名查找，签名见 `platform/modules.py` 的 Protocol，返回 `CommandReport(ok, lines)`：

| 命令 | 导出名 | 由谁导出 | 签名 |
|---|---|---|---|
| `cicada notify --title --body` | `cli.notify` | notifications | `async (*, title: str, body: str) -> CommandReport` |
| `cicada set-password [--stdin]` | `cli.set_password` | identity | `async (*, password: str) -> CommandReport`；密码不合规抛 `ValueError`，消息直接显示 |
| `cicada reindex [--batch-size] [--tokens]` | `cli.reindex` | records | `async (*, batch_size: int, tokens_only: bool) -> CommandReport` |
| `cicada check-models` | `cli.check_models` | 模型层 | `async () -> CommandReport` |

命令行进程（`ctx.process == "cli"`）也会调用 `on_startup` / `on_shutdown`。

### 4.8 中间件（identity 用）

```python
from starlette.middleware import Middleware
DomainModule(name="identity", middlewares=[Middleware(SessionMiddleware, verify=verify_session)])
```

中间件由外到内：RequestId（含访问日志）→ 兜底异常转换 → 各模块中间件（按模块顺序）→ 路由。中间件里抛已登记的异常也会被转换成统一响应体；直接拒绝时用 `cicada.platform.api.error_response(status, code)`。免会话名单里的健康检查路径见 `cicada.platform.health.HEALTH_PATHS`。

## 5. 迁移

- 平台迁移 `0001_platform` 已建好 `settings`、`jobs`、`events`、`files`、`notify_wakeup()` 和 `vector` 扩展。
- 本领域第一份迁移（在 `backend/` 下）：

  ```sh
  uv run alembic revision --autogenerate -m "create records tables" \
      --head 0001_platform --branch-label records --rev-id 0001_records
  ```

  之后：`uv run alembic revision --autogenerate -m "..." --head records@head`。
- 需要别的分支先执行（例如外键指向另一个领域的表）时，用 `depends_on = "0001_records"`。
- 自动生成后必须人工检查；触发器、函数、`CHECK` 约束用 `op.execute()` 手写。
- 执行：`uv run cicada migrate`（`alembic upgrade heads`）。api、worker 启动时检查版本：有未执行的迁移就拒绝启动；数据库领先于代码（回滚了代码）只告警。

## 6. 测试

- 位置 `tests/<领域>/`，**每个测试目录都要有 `__init__.py`**（否则 `tests/platform` 这类目录名会遮住标准库）。
- 用例测试：`tests/fakes.py` 的 `FakeClock`、`InMemoryEventLog`、`InMemoryJobQueue`、`InMemoryUnitOfWork`（继承它挂上内存版仓储），不需要数据库。
- 数据库测试：`database` fixture（每个测试前清空全部表）；接口测试：`client`（装配 `MODULE_BUILDERS` 里的全部模块）或 `client_factory([build])`（只装配指定模块）。
- 运行（只能用分配给自己的测试库，库名必须含 `test`，会被删库重建）：

  ```sh
  CICADA_TEST_DATABASE_URL=postgresql+asyncpg://cicada:cicada@localhost:55432/cicada_test_<你的库> \
  CICADA_TEST_MIGRATION_TARGETS=0001_platform,0001_records \
  uv run pytest tests/records
  ```

  设置 `CICADA_TEST_MIGRATION_TARGETS` 时只升级到这些 revision，并关闭启动时的版本检查；不设置时 `upgrade heads`。
- worker 相关的集成测试可参考 `tests/platform/test_wakeup.py` 的 `build_test_worker`、`running`。

## 7. 接入后的自查

- [ ] `module.py` 只组装，不含业务逻辑；domain、app 没有 import `cicada.platform`。
- [ ] 已加进 `MODULE_BUILDERS`，依赖顺序正确；`uv run cicada error-codes` 能看到本领域错误码。
- [ ] 迁移的 `down_revision` 指向 `0001_platform` 或本分支上一个版本；`uv run cicada migrate` 后 `uv run alembic check` 没有差异。
- [ ] `uv run ruff format . && uv run ruff check . && uv run mypy src && uv run lint-imports && uv run pytest` 全部通过。
