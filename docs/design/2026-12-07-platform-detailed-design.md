# 平台层详细设计

- 作者：Claude Code（根据需求讨论起草）
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：评审中

对应总方案 §2（总体架构）、§4.8（可观测与备份）、§4.9（worker 唤醒机制）、§6（数据模型中属于平台的表）。共用约定见 [详细设计索引](2026-12-07-detailed-design-index.md)，分层规则见 [后端架构规范](../standards/2026-12-07-backend-architecture.md)。

**包含**：`backend/src/cicada/platform/` 下除 `llm/` 以外的全部模块，两个组合根 `main.py`、`worker.py`，以及命令行入口 `cli.py`。

**不包含**：

- 模型网关 `platform/llm/`、`llm_calls` 表、`models.yaml` 的格式：见 [模型层](2026-12-07-model-layer-detailed-design.md)。
- 登录、密码、CSRF、限流、SSRF：见 [鉴权与安全](2026-12-07-identity-security-detailed-design.md)。`set-password` 只在本文给出命令入口。
- 各领域的表、用例和截止时间来源（例如提醒的 `next_fire_at`）：见各领域文档。本文只定义它们接入平台的接口。
- 镜像、Compose、备份脚本、进程的启动参数：见 [部署与运维](2026-12-07-deployment-detailed-design.md)。

---

## 1. 模块清单

```
backend/src/cicada/
  main.py                 # 组合根：API 进程 create_app()
  worker.py               # 组合根：worker 进程 create_worker()
  bootstrap.py            # 两个组合根共用的组装代码（数据库、模型网关、各领域用例），见 §10
  cli.py                  # 命令行入口
  platform/
    config.py             # Settings
    clock.py              # utcnow()，统一的 UTC 时间来源
    logging.py            # JSON 日志、上下文绑定
    api.py                # ApiResponse、Page、错误码登记、全局异常处理、RequestId 中间件、SSE 编码
    idempotency.py        # Idempotency-Key
    db.py                 # Database（engine、sessionmaker）、Base、SqlAlchemyUnitOfWork 基类
    settings_store.py     # settings 表读写
    jobs.py               # SqlJobQueue（入队）、JobRunner（认领、执行、重试）、JobHandler 注册
    wakeup.py             # WakeupListener、DeadlineSource、CronSource、Worker 主循环
    events.py             # SqlEventLog
    files.py              # FileStorage
    health.py             # 健康检查和系统状态路由
    maintenance.py        # 每日维护任务：清理未挂接文件、临时文件、旧任务
    llm/                  # 见模型层文档
```

`platform` 里不出现任何业务概念（记录、提醒、会话……）。它可以被各领域的 `adapters` 和组合根 import，不能被 `domain`、`app` import（import-linter 契约已覆盖）。

---

## 2. 配置

### 2.1 Settings

`platform/config.py` 用 pydantic-settings 定义，环境变量统一前缀 `CICADA_`，启动时加载并校验，缺少必填项立即退出。也读取工作目录下的 `.env`（仅开发环境使用，生产由 Compose 注入环境变量）。

```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CICADA_", env_file=".env", extra="ignore")

    env: Literal["dev", "prod"] = "prod"
    database_url: PostgresDsn                     # postgresql+asyncpg://user:pass@db:5432/cicada
    data_dir: Path = Path("/data")                # 文件、临时文件的根目录
    models_config: Path = Path("config/models.yaml")
    public_base_url: AnyHttpUrl                   # https://cicada.example.com，推送链接、VAPID subject 用

    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"

    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_statement_timeout_ms: int = 30_000

    max_upload_mb: int = 50
    worker_concurrency: int = 4                   # worker 同时执行的任务数上限
    worker_shutdown_grace_seconds: int = 30
    job_max_attempts: int = 5

    events_retention_days: int = 0                # 0 表示永久保留
    idempotency_ttl_hours: int = 24
    file_pending_ttl_hours: int = 24
```

| 环境变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `CICADA_DATABASE_URL` | 是 | — | SQLAlchemy 格式，驱动固定 `asyncpg` |
| `CICADA_PUBLIC_ORIGIN` | 是 | — | 对外访问地址，必须是 https（开发环境允许 http://localhost） |
| `CICADA_DATA_DIR` | 否 | `/data` | Compose 挂载的数据卷 |
| `CICADA_MODELS_CONFIG` | 否 | `config/models.yaml` | 相对 `backend/`；内容格式见模型层文档 |
| `CICADA_ENV` | 否 | `prod` | `dev` 时允许 http、日志改为 console 格式 |
| 其余 | 否 | 见上 | — |

鉴权相关的配置（`CICADA_JWT_SECRET` 等）由鉴权文档定义，同样放进这个 `Settings`。模型服务的密钥（`DEEPSEEK_API_KEY` 等）不进 `Settings`，由 `models.yaml` 里的 `${...}` 引用，模型层负责展开。

### 2.2 使用规则

- `Settings` 只在组合根里实例化一次，按需把具体字段（不是整个对象）传给适配器。
- domain 和 app 不读环境变量，也不拿到 `Settings`。用例需要的参数（例如上传大小上限）通过构造函数传入。
- 用户可在界面上改的偏好（时区、语言）不放环境变量，放 `settings` 表（§5.4）。

---

## 3. 日志与 request id

### 3.1 日志格式

标准库 `logging` + 自定义 `JsonFormatter`，每行一个 JSON 对象，写到 stdout，由 Docker 收集：

```json
{"ts":"2026-12-07T10:15:02.123Z","level":"INFO","logger":"cicada.records.adapters.web","msg":"抓取网页完成","request_id":"5f2c…","job_id":"812","record_id":"123","duration_ms":842}
```

- 固定字段：`ts`（UTC，毫秒）、`level`、`logger`、`msg`。
- 上下文字段：从 contextvars 自动带上 `request_id`、`job_id`、`job_type`、`conversation_id`、`turn_id`（有就带，没有就省略）。
- 调用方字段：`logger.info("抓取网页完成", extra={"record_id": ..., "duration_ms": ...})`。
- 异常：`exc_info` 渲染成 `exc_type`、`exc_message`、`stack` 三个字段。
- `CICADA_LOG_FORMAT=console` 时输出人类可读的单行格式，开发用。

**不写进日志的内容**：记录原文、对话内容、提示词、模型输出、文件内容、密码、token、Cookie。日志里只写 ID、长度、耗时、状态码。需要排查内容时去数据库看。

### 3.2 上下文绑定

```python
# platform/logging.py
_log_context: ContextVar[Mapping[str, str]] = ContextVar("log_context", default={})

@contextmanager
def bind_log_context(**fields: str) -> Iterator[None]:
    token = _log_context.set({**_log_context.get(), **fields})
    try:
        yield
    finally:
        _log_context.reset(token)

def current_request_id() -> str | None:
    return _log_context.get().get("request_id")
```

- API 进程：RequestId 中间件为每个请求绑定 `request_id`。
- worker 进程：执行每个任务时绑定 `request_id=f"job-{job_id}"`、`job_id`、`job_type`；处理提醒到点时绑定 `request_id=f"wake-{uuid}"`。
- 事件日志（§8）写入时自动取当前的 `request_id`，用来把一次请求里的事件串起来。

### 3.3 RequestId 中间件

写成纯 ASGI 中间件，不用 Starlette 的 `BaseHTTPMiddleware`（它对流式响应有额外缓冲和取消问题，SSE 要用）。

1. 读请求头 `X-Request-Id`：只接受 1–64 位的 `[A-Za-z0-9_-]`，否则丢弃。
2. 没有就生成 `uuid4().hex`。
3. `bind_log_context(request_id=...)` 包住整个请求。
4. 在响应头写回 `X-Request-Id`。
5. 请求结束写一条访问日志：`method`、`path`（路由模板，不含查询参数）、`status`、`duration_ms`。健康检查请求不记访问日志。

中间件顺序（外到内）：RequestId → 访问日志 → CSRF（鉴权文档）→ 路由。

---

## 4. 统一响应、错误码、幂等

### 4.1 响应模型

```python
# platform/api.py
class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

class ApiResponse[T](ApiModel):
    code: str = "OK"
    message: str = "成功"
    data: T | None = None
    request_id: str                       # 序列化为 requestId

class Page[T](ApiModel):
    items: list[T]
    total: int
    page: int
    page_size: int                        # 序列化为 pageSize

def ok[T](data: T, *, status_code: int = 200) -> JSONResponse: ...

class PageParams(ApiModel):               # 由 adapters/api 用 Depends 注入
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)
```

- 所有接口的请求和响应模型都继承 `ApiModel`，保证 JSON 字段是 camelCase。
- 路由的 `response_model` 写 `ApiResponse[XxxOut]`，这样 OpenAPI 里能看到完整的响应结构，前端用它生成类型。
- 例外：对话的 SSE 流和文件下载不套 `ApiResponse`（后端架构规范第 5 节）。`platform/api.py` 提供 `encode_sse(event: str, data: ApiModel) -> bytes`，按 `event: <name>\ndata: <json>\n\n` 编码，供 assistant 的适配器使用。

### 4.2 错误码登记与汇总

每个领域在 `adapters/api/errors.py` 里登记「异常类型 → (HTTP 状态, 错误码)」。组合根把它们汇总到一个 `ErrorRegistry`：

```python
# platform/api.py
class ErrorRegistry:
    def __init__(self) -> None:
        self._by_type: dict[type[Exception], tuple[int, str]] = {}
        self._codes: dict[str, int] = {}

    def register(self, mapping: Mapping[type[Exception], tuple[int, str]]) -> None:
        for exc_type, (status, code) in mapping.items():
            if not CODE_RE.fullmatch(code):          # ^[A-Z][A-Z0-9_]*$
                raise ValueError(f"错误码格式不对: {code}")
            if self._codes.get(code, status) != status:
                raise ValueError(f"错误码 {code} 登记了两个不同的 HTTP 状态")
            self._by_type[exc_type] = (status, code)
            self._codes[code] = status

    def lookup(self, exc: Exception) -> tuple[int, str] | None:
        for cls in type(exc).__mro__:                # 子类可以继承父类的登记
            if cls in self._by_type:
                return self._by_type[cls]
        return None
```

全局异常处理器（`install_exception_handlers(app, registry)`）：

| 异常 | HTTP | code | message | data |
|---|---|---|---|---|
| 已登记的领域异常 | 登记值 | 登记值 | `str(exc)`（领域异常的消息按「可以给用户看」来写） | 异常的 `details` 属性（如果有） |
| `RequestValidationError` | 400 | `INVALID_ARGUMENT` | 「参数不正确」 | `{"errors": [{"field": "body.text", "message": "..."}]}` |
| Starlette `HTTPException` | 原状态 | 401→`UNAUTHENTICATED`、403→`PERMISSION_DENIED`、404/405→`NOT_FOUND`、409→`CONFLICT`、413→`PAYLOAD_TOO_LARGE`*、429→`RATE_LIMITED`*，其余→`INTERNAL` | 对应的中文说明 | — |
| 其它未捕获异常 | 500 | `INTERNAL` | 「服务器内部错误」 | —（堆栈只写日志） |

\* `PAYLOAD_TOO_LARGE`、`RATE_LIMITED` 不在后端架构规范的通用错误码表里，见「待定问题」1。

响应体里的 `requestId` 都取当前上下文的 request id。

`cicada error-codes` 命令（§11）打印汇总后的错误码表，前端维护 `shared/api/errors.ts` 时对照。测试里断言所有领域的错误码不重复、格式正确。

### 4.3 Idempotency-Key

用途：前端离线暂存的记录在联网后补发，以及弱网下用户重复点击。Phase 0 只有 `POST /api/v1/records` 和 `POST /api/v1/records/files` 需要幂等。

**决定（共用约定第 10 节第 5 条）**：Phase 0 不建通用的 `idempotency_keys` 表。幂等由 `records.idempotency_key` 唯一列在创建记录的同一事务内保证，细节见[记录与检索](2026-12-07-records-detailed-design.md)。这样比通用表更严格：不存在「用例已提交、响应还没写回」的窗口。

平台层只提供两样通用的东西：

- `platform/api.py` 里的依赖 `idempotency_key_header()`：读取 `Idempotency-Key` 请求头，校验是 36 位 UUID 格式，不合法返回 400 `INVALID_ARGUMENT`。
- 冲突的统一表达：领域抛出「同键不同内容」的异常，映射为 409 `CONFLICT`。

以后出现第二个需要幂等、又不便在领域表里存键的接口时，再引入通用表（结构可参考本文 2026-12-07 的初稿：键、请求哈希、状态、保存的响应、过期时间）。

## 5. 数据库

### 5.1 engine 与 session

```python
# platform/db.py
NAMING_CONVENTION = {
    "ix": "%(table_name)s_%(column_0_N_name)s_idx",
    "uq": "%(table_name)s_%(column_0_N_name)s_key",
    "ck": "%(table_name)s_%(constraint_name)s_check",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "pk": "%(table_name)s_pkey",
}

class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

class Database:
    def __init__(self, url: str, *, pool_size: int, max_overflow: int,
                 statement_timeout_ms: int, application_name: str) -> None:
        self.engine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=True,
            connect_args={"server_settings": {
                "application_name": application_name,          # cicada-api / cicada-worker
                "statement_timeout": str(statement_timeout_ms),
                "timezone": "UTC",
            }},
        )
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def dispose(self) -> None:
        await self.engine.dispose()
```

- 所有领域的 ORM 模型都继承同一个 `Base`，命名规则统一，Alembic 自动生成的约束名稳定。
- 数据库会话的时区固定为 UTC；应用里的 `datetime` 一律带时区（`platform/clock.py` 的 `utcnow()` 返回 `datetime.now(UTC)`）。
- 连接数：API 进程 5 + 5；worker 进程 `worker_concurrency + 2`，外加 1 条专用的 LISTEN 连接。PostgreSQL 默认 100 个连接足够。

### 5.2 UnitOfWork

平台提供 async 版的基类，各领域在自己的 `adapters/db` 里继承，挂上本领域的仓储：

```python
# platform/db.py
class SqlAlchemyUnitOfWork:
    """一次用例对应一个事务；退出上下文时未提交的修改全部回滚。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __aenter__(self) -> Self:
        self.session = self._session_factory()
        self.events = SqlEventLog(self.session)       # 事件和业务数据同一个事务
        self.jobs = SqlJobQueue(self.session)         # 入队和业务数据同一个事务
        self._bind_repositories(self.session)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.session.rollback()                 # 已提交时是空操作
        await self.session.close()

    async def commit(self) -> None:
        await self.session.commit()

    def _bind_repositories(self, session: AsyncSession) -> None:
        """子类在这里创建本领域的仓储。"""
```

```python
# records/adapters/db/uow.py（示意，归记录文档）
class RecordsUnitOfWork(SqlAlchemyUnitOfWork):
    def _bind_repositories(self, session: AsyncSession) -> None:
        self.records = SqlRecordRepository(session)
```

**事件和任务跟着业务事务走**：UoW 上的 `events`、`jobs` 与仓储共用同一个 session。所以「建记录 + 写事件 + 入队加工任务」要么一起成功、要么一起回滚；任务入队触发的 NOTIFY 也是在提交时才发出（§6.2）。各领域在 `app/ports.py` 的 UoW 协议里声明 `events: EventLog`、`jobs: JobQueue` 两个属性即可，不需要另外注入。

测试用的内存版 UoW 见 §12.2。

### 5.3 Alembic

- 目录：`backend/alembic/`，`env.py` 用 async engine（`connection.run_sync(do_run_migrations)` 的写法，以 Alembic 官方 async 模板为准）。
- `env.py` 显式 import 各领域的 `adapters/db/models.py`，让 `Base.metadata` 包含所有表。`env.py` 在包外，不受分层规则约束。
- 文件名模板：`%%(year)d%%(month).2d%%(day).2d_%%(hour).2d%%(minute).2d_%%(slug)s`，例如 `20261207_1030_create_platform_tables.py`。
- 自动生成后必须人工检查；扩展、触发器、函数、`CHECK` 约束用 `op.execute()` 手写。
- 第一份迁移：`CREATE EXTENSION IF NOT EXISTS vector;`、平台的表（`settings`、`jobs`、`events`、`files`）、唤醒函数 `notify_wakeup()` 和 `jobs` 的触发器。各领域的表和触发器（例如 `reminders` 的唤醒触发器）放在各自的迁移里。
- 执行：`cicada migrate`（等价于 `alembic upgrade head`）。部署时先迁移，再启动 api 和 worker（部署文档）。api 和 worker 启动时检查数据库版本是否等于代码里的 head，不等就拒绝启动并打印提示，不自动迁移。

### 5.4 settings 表

```sql
CREATE TABLE settings (
  key        text PRIMARY KEY,
  value      jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
```

```python
# platform/settings_store.py
class SettingsStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None: ...
    async def get(self, key: str) -> JsonValue | None: ...
    async def set(self, key: str, value: JsonValue) -> None: ...          # INSERT ... ON CONFLICT (key) DO UPDATE
    async def get_or_create(self, key: str, factory: Callable[[], JsonValue]) -> JsonValue:
        """不存在时用 factory 生成并写入；并发时以先写入的为准（ON CONFLICT DO NOTHING 后再读一次）。"""
```

- 键的命名和归属见共用约定 §2。平台自己使用的键：`user.timezone`（默认 `Asia/Shanghai`）、`user.locale`（默认 `zh-CN`）、`platform.cron.<名字>.last_run_at`（§7.4）、`platform.backup.last_success_at`（备份脚本写入，部署文档）。
- 各领域不直接用 `SettingsStore` 的键名拼字符串，而是在自己的适配器里包一层有类型的访问器（例如 identity 的 `CredentialStore`），键名只出现在那一个地方。
- `get_or_create` 用于首次启动自动生成的密钥（`identity.jwt_secret`、`notifications.vapid`）。
- `user.timezone` 改动后要让 worker 按新时区重算定时任务，所以 `settings` 上也挂唤醒触发器（只针对这个键）：

```sql
CREATE TRIGGER settings_wakeup
  AFTER INSERT OR UPDATE ON settings
  FOR EACH ROW WHEN (NEW.key = 'user.timezone')
  EXECUTE FUNCTION notify_wakeup();
```

---

## 6. 任务队列

### 6.1 表结构

```sql
CREATE TABLE jobs (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  type         text NOT NULL,                       -- <领域>.<动作>，见共用约定 §4.1
  payload      jsonb NOT NULL DEFAULT '{}',         -- 内部数据，键用 snake_case
  status       text NOT NULL DEFAULT 'queued'
               CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
  priority     smallint NOT NULL DEFAULT 0,         -- 越大越先执行
  attempts     int NOT NULL DEFAULT 0,              -- 已开始执行的次数
  max_attempts int NOT NULL DEFAULT 5,
  run_after    timestamptz NOT NULL DEFAULT now(),
  locked_at    timestamptz,
  locked_by    text,                                -- worker 实例 ID：hostname-pid
  dedupe_key   text,
  last_error   text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  finished_at  timestamptz
);

-- 认领：找已到期的排队任务
CREATE INDEX jobs_ready_idx ON jobs (priority DESC, run_after, id) WHERE status = 'queued';
-- 去重：同类型、同去重键的任务，排队或执行中时只能有一个
CREATE UNIQUE INDEX jobs_dedupe_idx ON jobs (type, dedupe_key)
  WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running');
-- 找卡死的执行中任务
CREATE INDEX jobs_running_idx ON jobs (locked_at) WHERE status = 'running';
```

和总方案 §6.1 相比增加了 `priority`、`max_attempts`、`locked_by`、`dedupe_key`、`updated_at`、`finished_at`，`error` 改名为 `last_error`。

### 6.2 唤醒触发器

```sql
CREATE FUNCTION notify_wakeup() RETURNS trigger AS $$
BEGIN
  PERFORM pg_notify('cicada_wakeup', TG_TABLE_NAME);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER jobs_wakeup
  AFTER INSERT OR UPDATE OF run_after, status ON jobs
  FOR EACH ROW WHEN (NEW.status = 'queued')
  EXECUTE FUNCTION notify_wakeup();
```

和总方案 §4.9 的写法相比，这里改成行级触发器加 `WHEN (NEW.status = 'queued')`：只有「出现了新的待执行任务」（新入队、重试改回排队、`run_after` 被改）才唤醒 worker；worker 自己认领、完成任务时不会唤醒自己。同一事务里多行触发的通知内容相同，PostgreSQL 会合并成一条。

### 6.3 入队

```python
# platform/jobs.py
class SqlJobQueue:
    """实现各领域 app 里的 JobQueue 端口；绑定在 UoW 的 session 上。"""

    def __init__(self, session: AsyncSession) -> None: ...

    async def enqueue(
        self,
        type: str,
        payload: Mapping[str, JsonValue],
        *,
        run_after: datetime | None = None,
        dedupe_key: str | None = None,
        priority: int = 0,
        max_attempts: int | None = None,
    ) -> int | None:
        """返回任务 ID；去重键冲突（已有同类任务在排队或执行）时返回 None。"""
```

去重用 `INSERT ... ON CONFLICT (type, dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued','running') DO NOTHING RETURNING id`。例如 `records.process` 用 `dedupe_key=str(record_id)`，用户连点两次「重试」也只会排一个任务。

`payload` 只放 ID 和少量参数，不放正文；执行时由用例自己去读最新数据。

### 6.4 状态流转

```mermaid
stateDiagram-v2
    [*] --> queued: enqueue
    queued --> running: 认领（attempts+1）
    running --> succeeded: 处理器正常返回
    running --> queued: 可重试的失败，run_after = now + 退避
    running --> failed: 不可重试，或 attempts 达到 max_attempts
    running --> queued: worker 优雅退出时未完成（attempts-1）
    running --> queued: 卡死超时被回收
    queued --> cancelled: cicada jobs cancel
    failed --> queued: cicada jobs retry（attempts 清零）
```

### 6.5 认领、完成、失败

认领由 worker 的执行器在独立的短事务里做，一次最多认领「当前空闲槽位数」个，只认领有空槽的任务类型：

```sql
UPDATE jobs
SET status = 'running', locked_at = now(), locked_by = :worker_id,
    attempts = attempts + 1, updated_at = now()
WHERE id IN (
  SELECT id FROM jobs
  WHERE status = 'queued' AND run_after <= now() AND type = ANY(:types)
  ORDER BY priority DESC, run_after, id
  LIMIT :limit
  FOR UPDATE SKIP LOCKED
)
RETURNING id, type, payload, attempts, max_attempts;
```

处理器的结果：

| 处理器行为 | 任务结果 |
|---|---|
| 正常返回 | `succeeded`，写 `finished_at` |
| 抛 `RetryLater(delay)` | `queued`，`run_after = now + delay`，不算失败（用于「过几秒再查结果」的轮询式外部接口，例如火山引擎标准版） |
| 抛 `PermanentJobError` | 直接 `failed` |
| 抛其它异常 | `attempts < max_attempts` 时 `queued` + 退避；否则 `failed`。`last_error` 存异常类型和消息（截断到 2000 字） |
| 超时（`asyncio.timeout`） | 按其它异常处理 |

退避：`delay = min(10s × 2^(attempts-1), 1h) × 随机 0.8–1.2`。默认 5 次：约 10s、20s、40s、80s 后重试，第 5 次失败进入 `failed`。

任务最终失败时，处理器负责把业务对象标成失败（例如记录 `status='failed'`），平台只管任务本身。为此处理器可以实现可选的 `on_final_failure(ctx, error)` 回调。

### 6.6 处理器注册

```python
@dataclass(frozen=True)
class JobContext:
    job_id: int
    type: str
    payload: Mapping[str, JsonValue]
    attempt: int                     # 第几次执行，从 1 开始
    max_attempts: int

@dataclass(frozen=True)
class JobHandler:
    type: str
    run: Callable[[JobContext], Awaitable[None]]
    concurrency: int = 1                          # 本类型同时执行的上限
    timeout: timedelta = timedelta(minutes=10)
    max_attempts: int | None = None               # None 时用 Settings.job_max_attempts
    on_final_failure: Callable[[JobContext, BaseException], Awaitable[None]] | None = None

class JobHandlerRegistry:
    def register(self, handler: JobHandler) -> None: ...   # 类型重复登记直接报错
    def get(self, type: str) -> JobHandler | None: ...
```

队列里出现没有登记处理器的类型时，任务直接标 `failed`，`last_error` 写「没有处理器」，并记一条 ERROR 日志。

### 6.7 卡死任务回收

worker 被强杀（OOM、断电）时，执行中的任务会一直停在 `running`。两层处理：

1. **启动时**：本实例启动前就处于 `running`、`locked_by` 不是任何在线 worker 的任务，全部改回 `queued`（单 worker 部署时就是全部 `running` 任务）。在线 worker 通过 `pg_stat_activity` 里 `application_name = 'cicada-worker-listen'` 的连接判断。
2. **运行中**：`locked_at + 该类型 timeout + 1 分钟` 仍未结束的任务视为卡死，改回 `queued`。这个时间点作为一个截止时间加入唤醒循环（§7.3 的 `JobsSource`），不需要定时扫描。

---

## 7. worker 唤醒循环

总方案 §4.9 的落地。没有待办时 worker 阻塞在等待上，不查库、不占 CPU。

### 7.1 结构

```mermaid
flowchart LR
    PG[("PostgreSQL<br/>NOTIFY cicada_wakeup")] -->|LISTEN 专用连接| L[WakeupListener]
    L -->|wake.set| W[Worker 主循环]
    W -->|run_due / next_deadline| J[JobsSource]
    W -->|run_due / next_deadline| R[RemindersSource<br/>提醒文档实现]
    W -->|run_due / next_deadline| C[CronSource]
    J -->|认领| E[执行器<br/>全局并发 + 按类型并发]
    E -->|任务结束 wake.set| W
    C -->|到点入队| PG
```

### 7.2 截止时间来源接口

```python
# platform/wakeup.py
class DeadlineSource(Protocol):
    name: str

    async def run_due(self, now: datetime) -> None:
        """处理所有已到期的事。必须把到期的事处理掉或推迟，否则主循环会立刻再次醒来。"""

    async def next_deadline(self) -> datetime | None:
        """下一件事的时间；没有待办返回 None。"""
```

| 来源 | 实现位置 | `run_due` | `next_deadline` |
|---|---|---|---|
| `JobsSource` | `platform/wakeup.py` | 按空闲槽位认领已到期任务交给执行器；回收卡死任务 | min(下一个排队任务的 `run_after`，最早卡死时间)；**执行器没有空槽时，不计入排队任务的时间**（等任务结束再醒，避免空转） |
| `RemindersSource` | `reminders/adapters/worker.py`（提醒文档） | 调用 `FireDueReminders` 用例 | 调用 `NextDueTime` 用例 |
| `CronSource` | `platform/wakeup.py` | 到点的定时项入队对应任务，更新 `last_run_at` | 所有定时项中最近的下一次时间 |

### 7.3 主循环

```python
class Worker:
    def __init__(self, listener: WakeupListener, sources: Sequence[DeadlineSource],
                 executor: JobExecutor, *, shutdown_grace: timedelta) -> None:
        self._wake = asyncio.Event()
        self._stopping = False
        self._source_backoff: dict[str, datetime] = {}     # 出错的来源暂缓到某时
        ...

    async def run(self) -> None:
        await self._executor.recover_orphans()             # §6.7 第 1 层
        await self._listener.start(on_notify=self._wake.set, on_reconnect=self._wake.set)
        while not self._stopping:
            self._wake.clear()                             # 先清标志再查库，查库期间来的通知不会丢
            now = utcnow()
            for source in self._sources:
                if self._paused(source, now):
                    continue
                try:
                    await source.run_due(now)
                    self._source_backoff.pop(source.name, None)
                except Exception:
                    logger.exception("截止时间来源出错", extra={"source": source.name})
                    self._pause(source, now)               # 5s 起，翻倍，最长 5 分钟
            deadline = await self._next_deadline()
            await self._sleep_until(deadline)              # 等 wake 或到点；deadline 为 None 时只等 wake
        await self._shutdown()

    async def _sleep_until(self, deadline: datetime | None) -> None:
        timeout = None if deadline is None else max(0.0, (deadline - utcnow()).total_seconds())
        try:
            async with asyncio.timeout(timeout):
                await self._wake.wait()
        except TimeoutError:
            pass

    def stop(self) -> None:                                # SIGTERM / SIGINT 处理器调用
        self._stopping = True
        self._wake.set()
```

- `_next_deadline()` 取所有来源的最小值；暂缓中的来源用它的暂缓结束时间代替。
- **防空转**：一个来源报错后如果不暂缓，它的截止时间仍在过去，主循环会不停地醒来重试。所以出错的来源按 5 秒起、翻倍、最长 5 分钟暂缓。
- asyncio 的超时基于单调时钟，系统时间被 NTP 微调不影响；截止时间每圈都重算，所以也不会累积误差。

### 7.4 定时任务（CronSource）

Phase 0 只有一个定时项：每日维护（§9.3）。Phase 1 的每日小结、周回顾由自进化文档登记，同样走这里。

```python
@dataclass(frozen=True)
class CronEntry:
    name: str                    # 例如 platform.maintenance
    schedule: str                # cron 表达式，按 user.timezone 解释，例如 "0 4 * * *"
    job_type: str                # 到点后入队的任务类型
    payload: Mapping[str, JsonValue] = field(default_factory=dict)
    catch_up: bool = True        # worker 停机错过了，启动后补跑一次（只补一次）
```

- 下一次时间用 croniter 计算（第三方库，用法以其官方文档为准），在 `user.timezone` 下算出本地时间再转 UTC。夏令时问题对默认时区 `Asia/Shanghai` 不存在。
- 每个定时项的上次执行时间存 `settings` 的 `platform.cron.<name>.last_run_at`。到点入队时用 `dedupe_key=<name>:<计划时间>`，即使两个 worker 同时触发也只会入队一次。
- 补跑：启动时如果 `last_run_at` 早于「上一个计划时间」，立即入队一次。

### 7.5 LISTEN 连接与断线重连

```python
class WakeupListener:
    """一条独立于连接池的 asyncpg 连接，只做 LISTEN。"""

    async def start(self, *, on_notify: Callable[[], None], on_reconnect: Callable[[], None]) -> None:
        self._on_notify, self._on_reconnect = on_notify, on_reconnect
        await self._connect()

    async def _connect(self) -> None:
        self._conn = await asyncpg.connect(
            self._dsn,                                    # 由 SQLAlchemy URL 去掉 +asyncpg 得到
            server_settings={"application_name": "cicada-worker-listen"},
        )
        self._conn.add_termination_listener(self._on_terminated)
        await self._conn.add_listener("cicada_wakeup", self._handle)

    def _handle(self, conn: object, pid: int, channel: str, payload: str) -> None:
        self._on_notify()                                  # payload 是表名，只用于调试日志

    def _on_terminated(self, conn: object) -> None:
        asyncio.get_running_loop().create_task(self._reconnect_forever())

    async def _reconnect_forever(self) -> None:
        delay = 1.0
        while True:
            try:
                await self._connect()
                self._on_reconnect()                       # 断线期间的通知已丢失，唤醒主循环全量重算
                return
            except (OSError, asyncpg.PostgresError):
                logger.warning("LISTEN 连接重连失败，%s 秒后重试", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
```

- 断线期间主循环照常按已知的截止时间工作（任务认领走连接池，不依赖 LISTEN 连接），只是收不到「数据变了」的通知；重连后立即全量重算一次，补上遗漏。
- 回调签名、`add_termination_listener` 等以 asyncpg 官方文档为准。
- 数据库和 worker 在同一个 Compose 网络里，半开连接（对端消失但没有断开信号）的风险很低；部署时给 PostgreSQL 打开 TCP keepalive（部署文档）。

### 7.6 执行器

- 全局并发上限 `CICADA_WORKER_CONCURRENCY`（默认 4），每种任务类型再有自己的上限（`JobHandler.concurrency`，例如语音转写 2）。
- 每个任务是一个 asyncio task：绑定日志上下文 → `asyncio.timeout(handler.timeout)` 内执行 → 按 §6.5 落库结果 → `wake.set()` 让主循环有机会认领下一个。
- 任务各自通过用例拿数据库会话，执行器不共享会话。

### 7.7 优雅退出

1. 收到 SIGTERM：`stop()`，主循环不再认领新任务、不再处理新到期的提醒。
2. 等待执行中的任务结束，最多 `worker_shutdown_grace_seconds`（默认 30 秒）。
3. 超时仍未结束的任务取消（`task.cancel()`），并在独立事务里改回 `queued`、`attempts - 1`（这次不算失败）。
4. 关闭 LISTEN 连接和连接池。

Compose 里 worker 的 `stop_grace_period` 要大于这个时间（部署文档设为 40 秒）。

### 7.8 时序：录入一条记录

```mermaid
sequenceDiagram
    participant API as API 进程
    participant DB as PostgreSQL
    participant W as Worker 主循环
    participant E as 执行器
    API->>DB: 事务：INSERT records + events + jobs(records.process)
    API->>DB: COMMIT
    DB-->>W: NOTIFY cicada_wakeup（提交时发出）
    W->>W: wake.clear()，各来源 run_due
    W->>DB: 认领（SKIP LOCKED）
    W->>E: 启动任务
    W->>W: 算下一个截止时间，继续等待
    E->>E: 执行 ProcessRecord（转写 / 抓取 / 模型）
    E->>DB: UPDATE jobs SET status='succeeded'
    E-->>W: wake.set()
```

---

## 8. 事件日志

### 8.1 表结构

```sql
CREATE TABLE events (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  type         text NOT NULL CHECK (type ~ '^[a-z]+\.[a-z_]+\.[a-z_]+$'),
  subject_type text NOT NULL,                 -- 单数实体名：record、reminder、conversation……
  subject_id   text NOT NULL,
  data         jsonb NOT NULL DEFAULT '{}',
  request_id   text,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_type_created_idx ON events (type, created_at DESC);
CREATE INDEX events_subject_idx ON events (subject_type, subject_id, created_at DESC);

-- 只追加：禁止修改
CREATE FUNCTION events_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'events 只能追加，不能修改';
END $$ LANGUAGE plpgsql;
CREATE TRIGGER events_no_update BEFORE UPDATE ON events
  FOR EACH ROW EXECUTE FUNCTION events_append_only();
```

### 8.2 写入接口

```python
# platform/events.py
class SqlEventLog:
    """实现各领域 app 里的 EventLog 端口；绑定在 UoW 的 session 上，与业务数据同事务。"""

    def __init__(self, session: AsyncSession) -> None: ...

    async def append(self, type: str, subject_type: str, subject_id: str,
                     data: Mapping[str, JsonValue] | None = None) -> None:
        """request_id 自动取当前日志上下文；data 序列化后超过 8 KB 直接报错。"""
```

各领域在 `app/ports.py` 里的端口定义（每个领域一份，内容相同）：

```python
class EventLog(Protocol):
    async def append(self, type: str, subject_type: str, subject_id: str,
                     data: Mapping[str, JsonValue] | None = None) -> None: ...
```

写什么：

- 事件类型只能用共用约定 §4.2 里列出的（各领域文档可以补充）。
- `data` 只放 ID、状态、数量、耗时这类小字段，以及进化机制需要的行为信息（例如推迟了多久、撤销了哪个自动生成的提醒）。**不放记录原文和对话内容**，那些本来就在各自的表里，需要时按 `subject_id` 去查。
- 写事件失败会让整个用例事务回滚，所以 `data` 的大小和类型校验要在写之前做完。

### 8.3 保留策略

默认永久保留（`CICADA_EVENTS_RETENTION_DAYS=0`）。估算：单人每天几百条，一年约十万行、几十 MB，不需要清理，而且自进化机制要用历史。设了保留天数时，由每日维护任务删除更早的事件（删除不受只追加触发器限制）。

---

## 9. 文件存储与维护任务

### 9.1 表结构与目录

```sql
CREATE TABLE files (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  sha256        text NOT NULL UNIQUE,                  -- 内容相同只存一份
  mime          text NOT NULL,                         -- 按文件头识别，不信任客户端声明
  size          bigint NOT NULL,
  storage_path  text NOT NULL,                         -- 相对 <data_dir>/files
  original_name text,                                  -- 第一次上传时的文件名；每条记录自己的文件名存在记录里
  status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'attached')),
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX files_pending_idx ON files (created_at) WHERE status = 'pending';
```

```
<CICADA_DATA_DIR>/
  files/ab/cd/abcdef0123…      # sha256 的前两段做两级目录，文件名就是完整 sha256，无扩展名
  tmp/                         # 上传中、转码中的临时文件；必须和 files/ 在同一个卷，保证 rename 是原子的
```

### 9.2 接口

```python
# platform/files.py
@dataclass(frozen=True)
class StoredFile:
    id: int
    sha256: str
    mime: str
    size: int
    original_name: str | None

class FileStorage:
    async def save_stream(self, chunks: AsyncIterator[bytes], *, original_name: str | None,
                          max_bytes: int, allowed_mimes: Collection[str]) -> StoredFile:
        """边收边写临时文件并计算 sha256；超过 max_bytes 立即中止（FileTooLargeError）；
        识别出的类型不在 allowed_mimes 里则删除临时文件（UnsupportedMediaTypeError）。
        内容已存在则复用已有记录，删除临时文件。新文件状态为 pending。"""

    async def attach(self, session: AsyncSession, file_id: int) -> None:
        """在业务事务里把文件标成 attached；由引用它的领域调用。"""

    def path_of(self, file: StoredFile) -> Path: ...
    async def get(self, file_id: int) -> StoredFile | None: ...
    def temp_path(self, suffix: str = "") -> Path: ...   # 给转码等中间产物用
```

流程（以上传一个语音为例）：

1. 路由把请求体流式交给 `save_stream`，不整个读进内存。
2. 写完、校验通过后：`INSERT INTO files ... ON CONFLICT (sha256) DO NOTHING RETURNING id`；新文件把临时文件 `os.replace` 到最终路径。
3. 路由调用 records 的 `UploadFile` 用例，它在自己的事务里建记录并调用 `attach`。
4. 第 3 步失败（参数错、事务回滚）时文件停在 `pending`，由维护任务清理。

`FileTooLargeError`、`UnsupportedMediaTypeError` 是平台异常，由 records 的错误码登记映射为 `FILE_TOO_LARGE`（413）、`UNSUPPORTED_MEDIA_TYPE`（415）。允许的 MIME 清单和各类型的大小上限归记录文档。

类型识别按文件头（magic bytes），用 `filetype` 之类的库，以库的文档为准；识别不出来的按 `application/octet-stream` 处理。

文件下载的安全头（`Content-Disposition`、`nosniff`）见鉴权与安全文档。

### 9.3 每日维护任务（`platform.maintenance`）

由 CronSource 每天 04:00（用户时区）入队，单并发：

| 清理项 | 规则 |
|---|---|
| 未挂接的文件 | `status='pending'` 且超过 `file_pending_ttl_hours` 的行和对应文件删除（同一 sha256 没有被其它行引用时才删文件，实际上 sha256 唯一，直接删） |
| 无主文件 | `files/` 下没有对应行、且修改时间超过 24 小时的文件删除 |
| 临时文件 | `tmp/` 下超过 24 小时的文件删除 |
| 旧任务 | `succeeded` 超过 7 天、`failed` / `cancelled` 超过 30 天的任务删除 |
| 旧事件 | 仅当设置了 `events_retention_days` 时 |

每一项都记一条日志：删了多少行、多少字节。`platform.maintenance` 不在共用约定 §4.1 的任务类型表里，见「待定问题」3。

---

## 10. 组合根

### 10.1 共用组装：bootstrap.py

API 进程和 worker 进程需要同一批用例对象（例如两边都要 records 的用例）。为避免两份重复的组装代码，共用部分放 `bootstrap.py`，它属于组合根，可以 import 所有领域的适配器（见「待定问题」4）：

```python
# bootstrap.py
@dataclass
class Container:
    settings: Settings
    db: Database
    settings_store: SettingsStore
    files: FileStorage
    errors: ErrorRegistry
    llm: LlmGateway                     # 模型层文档
    records: RecordsModule              # 各领域的用例集合，结构由各领域文档定义
    assistant: AssistantModule
    reminders: RemindersModule
    notifications: NotificationsModule
    identity: IdentityModule

def build_container(settings: Settings, *, application_name: str) -> Container:
    db = Database(str(settings.database_url), pool_size=..., max_overflow=...,
                  statement_timeout_ms=..., application_name=application_name)
    ...
    errors = ErrorRegistry()
    for mapping in (records_errors.ERROR_CODES, assistant_errors.ERROR_CODES,
                    reminders_errors.ERROR_CODES, notifications_errors.ERROR_CODES,
                    identity_errors.ERROR_CODES, platform_errors.ERROR_CODES):
        errors.register(mapping)
    ...
```

构造顺序：被依赖的领域先建，例如先建 notifications，再把它的 `SendNotification` 用例交给 reminders 的 `Notifier` 适配器；先建 records 和 reminders，再建 assistant。

### 10.2 API 进程：main.py

```python
def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level, settings.log_format)
    c = build_container(settings, application_name="cicada-api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await check_schema_version(c.db)        # 数据库版本不是 head 就拒绝启动
        c.llm.start_background_checks()         # 检查配置的模型是否存在，不阻塞启动（模型层文档）
        yield
        await c.llm.aclose()
        await c.db.dispose()

    app = FastAPI(title="Cicada", lifespan=lifespan, docs_url="/api/docs" if settings.env == "dev" else None)
    app.add_middleware(...)                      # 顺序见 §3.3
    install_exception_handlers(app, c.errors)
    for router in (health_router(c), identity_router(c.identity), records_router(c.records),
                   assistant_router(c.assistant), reminders_router(c.reminders),
                   notifications_router(c.notifications)):
        app.include_router(router, prefix="/api/v1")
    return app
```

- 由 uvicorn 用工厂方式启动：`uvicorn cicada.main:create_app --factory`（`cicada serve` 封装了这条命令）。
- 单用户场景一个 uvicorn 进程足够；SSE 长连接是协程，不占线程。
- OpenAPI 文档生产环境不对外开放；`openapi.json` 仍可在登录后访问，供前端生成类型（`/api/v1/openapi.json`）。

### 10.3 worker 进程：worker.py

```python
def create_worker(settings: Settings | None = None) -> Worker:
    settings = settings or Settings()
    configure_logging(settings.log_level, settings.log_format)
    c = build_container(settings, application_name="cicada-worker")

    handlers = JobHandlerRegistry()
    handlers.register(JobHandler(
        type="records.process",
        run=lambda ctx: c.records.process_record(record_id=int(ctx.payload["record_id"])),
        concurrency=2, timeout=timedelta(minutes=30),
        on_final_failure=lambda ctx, err: c.records.mark_failed(int(ctx.payload["record_id"]), err),
    ))
    handlers.register(JobHandler(type="records.reindex", run=..., concurrency=1, timeout=timedelta(hours=2)))
    handlers.register(JobHandler(type="platform.maintenance", run=maintenance.run, concurrency=1))

    executor = JobExecutor(c.db, handlers, global_concurrency=settings.worker_concurrency, ...)
    sources = [
        JobsSource(c.db, executor),
        RemindersSource(c.reminders.fire_due, c.reminders.next_due_time),   # 提醒文档
        CronSource(c.settings_store, [CronEntry("platform.maintenance", "0 4 * * *", "platform.maintenance")]),
    ]
    listener = WakeupListener(to_asyncpg_dsn(settings.database_url))
    return Worker(listener, sources, executor,
                  shutdown_grace=timedelta(seconds=settings.worker_shutdown_grace_seconds))
```

- 「任务类型 → 用例」的映射只写在这里；用例不知道自己是被 API 还是 worker 调用。
- 每个任务的具体参数、并发和超时以各领域文档为准，上面是示意。

---

## 11. 命令行

入口 `cicada`（`pyproject.toml` 的 `[project.scripts] cicada = "cicada.cli:main"`），用 Typer 实现。

| 命令 | 参数 | 作用 |
|---|---|---|
| `cicada serve` | `--host 0.0.0.0` `--port 8000` `--reload`（仅开发） | 启动 API 进程 |
| `cicada worker` | `--concurrency N`（覆盖配置） | 启动 worker 进程 |
| `cicada migrate` | `--revision head` | 执行数据库迁移 |
| `cicada set-password` | `--stdin`（从标准输入读，供脚本用；默认交互输入两次、不回显） | 设置登录密码，业务逻辑见鉴权文档 |
| `cicada reindex` | `--batch-size 64` | 入队 `records.reindex`，换嵌入模型后用（记录文档） |
| `cicada check-models` | — | 检查 `models.yaml` 里的模型是否都存在、能否调通（模型层文档） |
| `cicada healthcheck` | `--api URL` 或 `--worker` | 容器健康检查：API 请求 `/api/v1/health/ready`；worker 检查 `pg_stat_activity` 里是否有 `cicada-worker-listen` 连接 |
| `cicada backup-status record` | `--file NAME` `--bytes N` | 备份脚本成功后调用，写 `settings` 键 `platform.backup.last_success_at`（部署文档） |
| `cicada notify` | `--title` `--body` | 给自己发一条推送（`data.kind = "ops"`），供宿主机上的运维脚本告警 |
| `cicada jobs list` | `--status failed` `--type records.process` `--limit 20` | 查看任务 |
| `cicada jobs retry` | `<id>` 或 `--all-failed` | 失败任务重新排队（attempts 清零） |
| `cicada jobs cancel` | `<id>` | 取消排队中的任务 |
| `cicada maintenance` | — | 立即执行一次每日维护 |
| `cicada error-codes` | `--format table\|json` | 打印汇总的错误码表 |

所有命令共用 `Settings`，在容器里执行：`docker compose exec api cicada <命令>`。

---

## 12. 可观测

### 12.1 健康检查和系统状态

| 接口 | 鉴权 | 用途 | 内容 |
|---|---|---|---|
| `GET /api/v1/health/live` | 否 | 进程存活，Docker 健康检查 | 永远 `{code: "OK", data: {status: "ok"}}` |
| `GET /api/v1/health/ready` | 否 | 能否服务，Caddy / 部署脚本用 | 数据库 `SELECT 1`（2 秒超时）、迁移版本是 head；不满足时 HTTP 503，`code` 见「待定问题」1 |
| `GET /api/v1/system/status` | 是 | 「我」页面的系统状态 | 见下 |

`system/status` 的 `data`：

```json
{
  "worker": { "online": true },
  "jobs": { "queued": 0, "running": 1, "failed": 2, "oldestQueuedAgeSeconds": 0 },
  "storage": { "dataDirBytes": 734003200, "freeBytes": 31457280000 },
  "lastBackupAt": "2026-12-07T19:00:03Z",
  "version": { "app": "0.1.0", "schema": "20261207_1030" }
}
```

- `worker.online` 来自 `pg_stat_activity` 里是否有 `cicada-worker-listen` 连接。worker 空闲时不写心跳（它在睡觉），所以不用心跳判断在线。
- 有失败任务、worker 离线、最近一次备份超过 48 小时时，「我」页面显示提醒（前端文档）。
- 模型用量和花费来自 `llm_calls`，接口 `GET /api/v1/usage-stats` 归模型层文档。

### 12.2 指标

Phase 0 不引入 Prometheus。可观测性靠三样：结构化日志（含耗时字段）、上面的系统状态接口、`llm_calls` 表。需要时再加 `/metrics`。

---

## 13. 测试

### 13.1 分层

| 层 | 方式 |
|---|---|
| domain、app（各领域） | 纯单元测试，用内存版 UoW 和假的端口实现，不需要数据库 |
| 平台的纯逻辑 | 单元测试：退避计算、错误码登记冲突检测、cron 下一次时间、SSE 编码、请求 ID 校验 |
| 仓储、任务队列、唤醒循环、文件存储 | 集成测试，用真实 PostgreSQL |
| 接口 | `httpx.AsyncClient` + `ASGITransport` 直接调 `create_app()`，数据库用真实 PostgreSQL |

### 13.2 内存版 UoW

```python
# tests/fakes.py
class InMemoryEventLog:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, str, Mapping[str, JsonValue]]] = []

    async def append(self, type: str, subject_type: str, subject_id: str,
                     data: Mapping[str, JsonValue] | None = None) -> None:
        self.events.append((type, subject_type, subject_id, data or {}))

class InMemoryJobQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, Mapping[str, JsonValue]]] = []

    async def enqueue(self, type: str, payload: Mapping[str, JsonValue], **_: object) -> int | None:
        self.jobs.append((type, payload))
        return len(self.jobs)

class InMemoryUnitOfWork:
    """各领域在测试里继承它，挂上内存版仓储。commit 之前的修改在退出时丢弃。"""

    def __init__(self) -> None:
        self.events = InMemoryEventLog()
        self.jobs = InMemoryJobQueue()
        self.committed = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        pass

    async def commit(self) -> None:
        self.committed = True
```

内存版仓储要模拟「未提交即丢弃」时，在 `__aenter__` 里做快照、`__aexit__` 里未提交则恢复；大多数用例测试只需要断言 `committed` 和写入的内容。

### 13.3 真实 PostgreSQL

- 用 testcontainers 启动 `pgvector/pgvector:pg16` 镜像（会话级 fixture，整个测试会话只起一次），然后执行 `alembic upgrade head`。本机没有 Docker 时，也可以通过 `CICADA_TEST_DATABASE_URL` 指向一个已有的测试库。
- 每个测试结束 `TRUNCATE` 所有业务表并 `RESTART IDENTITY`。不用「事务回滚」隔离，因为任务队列和 LISTEN/NOTIFY 的测试需要真正提交。
- 异步测试用 pytest-asyncio（或 anyio 插件），事件循环作用域与数据库 fixture 一致。

### 13.4 必测场景

**任务队列**

- 入队后同一事务回滚：任务不存在、worker 不被唤醒。
- 去重键：同类型同键第二次入队返回 None；第一个结束后可以再次入队。
- 两个执行器并发认领同一批任务：每个任务只被认领一次（SKIP LOCKED）。
- 失败重试：`run_after` 按退避推后，`attempts` 递增；达到上限进入 `failed` 并调用 `on_final_failure`。
- `RetryLater`：不增加失败计数语义，`run_after` 按指定时间。
- 超时：处理器超过 `timeout` 被取消，按失败处理。
- 没有处理器的任务类型：直接 `failed`。

**唤醒循环**

- 空闲：没有任务和提醒时，主循环在 `wait()` 上阻塞，测试期间对数据库的查询次数不增加（用 `pg_stat_statements` 或在仓储里计数）。
- 通知唤醒：另一条连接插入任务并提交，500 毫秒内开始执行。
- 截止时间唤醒：入队 `run_after = now + 300ms` 的任务，在 300–800 毫秒之间开始执行。
- 执行器满载：并发上限为 1 时排队的任务不会让主循环空转（查询次数有界）；前一个结束后后一个立即开始。
- 来源出错：模拟 `run_due` 抛异常，主循环按退避暂缓该来源，其它来源照常工作。
- LISTEN 断线：用 `pg_terminate_backend` 杀掉 `cicada-worker-listen` 连接，在断线期间插入任务；重连后任务被执行。
- 优雅退出：执行中的任务在宽限期内完成；超过宽限期的被改回 `queued`，`attempts` 不变。
- 启动回收：预置 `running` 状态的任务，worker 启动后它们回到 `queued`。
- 定时任务：把时钟设在计划时间之后启动，`catch_up` 补跑一次且只一次。

**其它**

- `Idempotency-Key` 请求头：格式不合法返回 400；幂等行为本身在记录领域测试。
- 文件：超过上限中止且不留临时文件；同内容上传两次只存一份；未挂接文件被维护任务清理。
- 事件：`UPDATE events` 被触发器拒绝；超过 8 KB 的 `data` 报错且业务事务回滚。
- 错误处理：已登记异常、校验错误、未登记异常分别得到正确的 HTTP 状态、`code` 和 `requestId`。

---

## 14. 待定问题

> 2026-12-07 交叉核对后：本节中涉及跨文档约定的条目，已在[详细设计索引与共用约定第 10 节](2026-12-07-detailed-design-index.md#10-汇总后已统一的决定)统一；用户已确认的决定见该文第 11 节。两处都没有提到的条目，按本节写的默认做法执行。

1. **通用错误码要不要扩充**：后端架构规范的通用错误码没有覆盖 413（请求体过大）、429（限流）、503（服务暂不可用）。本文暂用 `PAYLOAD_TOO_LARGE`、`RATE_LIMITED`，`health/ready` 不可用时暂用 `INTERNAL` + HTTP 503。建议在架构规范里补上 `PAYLOAD_TOO_LARGE`、`RATE_LIMITED`、`UNAVAILABLE` 三个通用错误码。
2. **`idempotency_keys` 表**：共用约定的表归属清单里没有这张表。建议加入，归属 platform。另一种做法是不要通用机制，只在 `records` 表加一个唯一的 `client_request_id` 列，由记录文档实现（更严格，但只覆盖记录）。需要选一种。
3. **`platform.maintenance` 任务类型**：共用约定 §4.1 只列了 `records.process`、`records.reindex`、`platform.backup`。建议加入 `platform.maintenance`；`platform.backup` 是否由 worker 触发，由部署文档决定。
4. **`bootstrap.py`**：后端架构规范写的是「依赖组装只在组合根中」。两个组合根共用的组装代码放在 `bootstrap.py`，本文把它视为组合根的一部分；如果认可，建议在架构规范 2.1 节的目录树里补上这个文件。
5. **`jobs` 表字段和总方案 §6.1 有出入**（增加字段、`error` 改名 `last_error`），触发器也从语句级改为带条件的行级（§6.2）。确认后同步更新总方案。
6. **OpenAPI 文档是否对外**：本文默认生产环境关闭 Swagger 页面，`openapi.json` 需要登录才能访问。前端生成类型通常在开发环境做，影响不大。
