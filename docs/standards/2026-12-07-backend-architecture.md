# 代码架构规范（Python 后端服务）

- 作者：project-init 初始化生成
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：已定稿

cicada 采用**整洁架构（六边形架构）**：业务规则放在中心，不依赖 Web 框架、ORM 和外部服务；外部世界通过"端口"（`Protocol` 接口）与"适配器"（实现）接入。业务规则因此可以不启动数据库、不起 Web 服务就完成测试，换框架或存储时业务代码不用动。

本文规定包结构、各层职责、依赖方向、对象转换、接口设计和横切关注点。模块内代码怎么写见 [Python 编码规范](./2026-12-07-python-coding-standards.md)。文中路径相对 `backend/`。第 2–5 节的代码示例用通用的 `order` 领域和同步写法说明结构；本项目的实际领域和必须遵守的差异（全部 async、agent 内核位置、流式接口等）见 [2.1 节](#21-cicada-的领域划分)。

## 1. 分层与依赖方向

```
          入站适配器                                出站适配器
   （adapters/api：FastAPI 路由）          （adapters/db：SQLAlchemy 仓储、外部服务客户端）
               │ 调用用例                                │ 实现 app 定义的端口
               ▼                                        ▼
         ┌─────────────── app（用例 + 端口）────────────────┐
         │                       │                        │
         │                       ▼                        │
         │             domain（实体、值对象、规则）          │
         └────────────────────────────────────────────────┘
```

**依赖只能指向内层**：adapters → app → domain。

| 层 | 目录 | 放什么 | 不能放什么 |
|---|---|---|---|
| domain | `<领域>/domain` | 实体和值对象（`dataclass`）、领域异常、只依赖自身状态的业务规则 | FastAPI、SQLAlchemy、Pydantic、日志、配置；只依赖标准库 |
| app | `<领域>/app` | 用例（一个用例一个模块）、端口（`Protocol`）、命令与结果对象、事务边界 | 请求对象、ORM 模型、SQL、HTTP 客户端 |
| adapters | `<领域>/adapters/<技术>` | 入站：路由、Pydantic 请求/响应模型、错误码登记；出站：ORM 模型、仓储实现、外部服务客户端 | 业务规则 |
| platform | `platform/` | 配置、日志与 request id、统一响应体与全局异常处理、数据库会话与 UnitOfWork 实现 | 任何业务概念 |
| 组合根 | `main.py` | `create_app()`：读取配置、创建适配器、注入用例、注册路由 | 业务逻辑 |

领域之间：一个领域的 domain 和 app 不 import 其它领域；需要调用其它领域时，在本领域 app 中定义端口，由本领域的适配器调用对方的用例。

## 2. 包结构

```
src/cicada/
  main.py                    # 组合根
  order/                     # 一个业务领域
    domain/
      model.py               # Order、OrderId、OrderStatus
      errors.py              # OrderNotFoundError、OrderAlreadyPaidError
    app/
      ports.py               # OrderRepository、UnitOfWork（Protocol）
      cancel_order.py        # 用例：一个模块一个用例
    adapters/
      api/
        router.py            # APIRouter
        schemas.py           # Pydantic 请求/响应模型及转换函数
        errors.py            # 本领域异常 → 错误码
      db/
        models.py            # SQLAlchemy 模型
        repository.py        # 实现 OrderRepository
  platform/
    config.py                # pydantic-settings
    logging.py               # 日志配置、request id（contextvars）
    api.py                   # ApiResponse、全局异常处理、中间件
    db.py                    # engine、session、SqlAlchemyUnitOfWork
tests/
  order/
    test_cancel_order.py     # 用内存版仓储测试用例
```

新增一个功能的顺序：domain 中补充实体行为和异常 → app 中新增用例模块，需要时在 `ports.py` 中增加端口方法 → adapters 中实现端口、增加路由和 schema、登记错误码 → 在 `main.py` 中注入。

### 2.1 Cicada 的领域划分

上面的 `order` 只是说明结构用的示例。本项目的实际结构如下（对应设计方案 [§4、§10](../design/2026-12-07-cicada-design.md)）：

```
src/cicada/
  main.py                    # 组合根：API 进程 create_app()
  worker.py                  # 组合根：worker 进程 create_worker()，维护「任务类型 → 用例」映射
  cli.py                     # 命令行入口：serve | worker | set-password | reindex | migrate
  records/                   # 记录：录入、加工流水线、检索
  assistant/                 # 问答 agent
  reminders/                 # 提醒
  notifications/             # Web Push
  identity/                  # 单用户登录
  platform/
    config.py  logging.py  api.py  db.py   # 同上
    llm/                     # 模型网关：openai-completions、volcengine-asr-realtime / volcengine-asr / openai-chat-audio 客户端，按角色路由，用量与计费
    jobs.py                  # 基于 PostgreSQL 的任务队列：入队、SKIP LOCKED 认领、退避重试
    wakeup.py                # LISTEN/NOTIFY + 截止时间的唤醒循环，不轮询（设计方案 §4.9）
    events.py                # 事件日志（追加写）
    files.py                 # 文件存储（本地卷）
```

| 领域 | 领域对象（domain） | 主要用例（app） | 端口（app/ports.py） | 适配器（adapters/） |
|---|---|---|---|---|
| records | `Record`（原文不可变）、`RecordKind`、`Chunk`、`ProcessingStatus` | `CaptureText`、`UploadFile`、`ProcessRecord`（加工流水线）、`SearchRecords`、`GetRecord`、`UpdateRecordTags`、`DeleteRecord`、`RetryProcessing` | `RecordRepository`、`FileStore`、`Transcriber`、`WebPageFetcher`、`ImageReader`、`DocumentParser`、`Enricher`、`Embedder`、`SearchIndex`、`JobQueue`、`EventLog` | `api`、`db`、`llm`、`asr`、`web`（抓取 + SSRF 检查）、`documents`、`search`（pgvector + jieba） |
| assistant | `Conversation`、`Message`（会话日志条目）、`Turn`、`ToolCall` | `Ask`（一轮对话，产出事件流）、`ListConversations`、`GetConversation` | `ChatModel`、`SessionLog`、`RecordSearch`、`ReminderBook`、`EventLog` | `api`（SSE）、`db`、`llm`、`records`（实现 `RecordSearch`，调用 records 用例）、`reminders`（实现 `ReminderBook`） |
| reminders | `Reminder`（状态流转、推迟、触发后推进到下一次）、`ReminderStatus` | `CreateReminder`、`UpdateReminder`、`SnoozeReminder`、`CompleteReminder`、`CancelReminder`、`ListReminders`、`FireDueReminders`、`NextDueTime` | `ReminderRepository`、`RecurrenceCalculator`、`Notifier`、`Clock`、`EventLog` | `api`、`db`、`rrule`（dateutil 实现 `RecurrenceCalculator`）、`notifications`（实现 `Notifier`，调用 notifications 用例） |
| notifications | `PushSubscription` | `Subscribe`、`Unsubscribe`、`SendNotification`、`SendTestNotification` | `SubscriptionRepository`、`PushSender`、`VapidKeyStore` | `api`、`db`、`webpush` |
| identity | `Credential` | `Login`、`Logout`、`SetPassword`、`VerifySession` | `CredentialStore`、`TokenIssuer`、`LoginThrottle` | `api`、`db`、`jwt` |

本项目和上文示例不同、需要特别遵守的约定：

- **全部 async**。端口方法写 `async def`，`UnitOfWork` 用 `async with`。阻塞或 CPU 密集的调用（jieba 分词、PDF 解析、图片处理）用 `asyncio.to_thread`，音频转码用 ffmpeg 子进程，不阻塞事件循环。
- **agent 内核在 `assistant/app`**：循环、钩子、工具注册、系统提示片段都是纯 Python，只依赖端口（设计方案 §4.4）。工具的参数 schema 用 dataclass 描述，转成 JSON Schema 的工作在 `adapters/llm` 中完成。
- **模型调用经端口**：各领域在 app 中定义自己需要的端口（`Enricher`、`ImageReader`、`ChatModel`、`Embedder`、`Transcriber`），适配器基于 `platform/llm` 实现。业务代码只认角色，不写死模型名。
- **事务内不调用模型和外部 HTTP**。加工流水线分阶段：读取记录并标记「处理中」→ 提交 → 调用 ASR、抓取、模型 → 新事务写回结果。
- **跨领域调用**：例如提醒到点要推送，`reminders/app/ports.py` 定义 `Notifier`，由 `reminders/adapters/notifications.py` 调用 notifications 的 `SendNotification` 用例；reminders 的 domain 和 app 不知道 Web Push 的存在。
- **RRULE 计算**：dateutil 不是标准库，所以「按重复规则算下一次」放在 `RecurrenceCalculator` 端口后面；「什么时候该推进、推进后状态怎么变」仍然写在 `Reminder` 的方法里。
- **事件日志**：每个领域在自己的 `ports.py` 中定义只有一个 `append` 方法的 `EventLog` 端口，由 `platform/events.py` 的实现注入。不为此引入跨领域共享的内核包，重复几行更简单。
- **worker 任务**：任务类型名形如 `records.process`；用例不感知自己是被 API 还是 worker 调用，映射关系只写在 `worker.py`。不要在任何地方新增定时轮询循环。

## 3. 端口与适配器

```python
# order/app/ports.py
from typing import Protocol, Self

from ..domain.model import Order, OrderId


class OrderRepository(Protocol):
    def get(self, order_id: OrderId) -> Order: ...
    def save(self, order: Order) -> None: ...


class UnitOfWork(Protocol):
    """一次用例对应的事务；退出上下文时未 commit 的修改全部回滚。"""

    orders: OrderRepository

    def __enter__(self) -> Self: ...
    def __exit__(self, *exc_info: object) -> None: ...
    def commit(self) -> None: ...
```

```python
# order/app/cancel_order.py
from dataclasses import dataclass

from ..domain.model import OrderId
from .ports import UnitOfWork


@dataclass(frozen=True)
class CancelOrderCommand:
    order_id: OrderId
    reason: str


class CancelOrder:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def __call__(self, cmd: CancelOrderCommand) -> None:
        with self._uow as uow:
            order = uow.orders.get(cmd.order_id)
            order.cancel(cmd.reason)  # 业务规则在领域对象里
            uow.orders.save(order)
            uow.commit()
```

- 端口用 `typing.Protocol` 定义，适配器不需要显式继承，mypy 会检查是否满足接口。
- 端口按用例的需要定义，宁小勿大。
- 仓储查不到时抛领域异常（`OrderNotFoundError`），不把 SQLAlchemy 的异常漏到 app 层。
- 测试用例时，用内存版的 `UnitOfWork` 和仓储替换数据库实现。

## 4. 对象模型与转换

| 对象 | 所在层 | 命名示例 | 说明 |
|---|---|---|---|
| 请求 / 响应模型 | adapters/api | `CancelOrderRequest`、`OrderResponse` | Pydantic 模型，负责接口参数校验和序列化 |
| 命令 / 结果 | app | `CancelOrderCommand`、`OrderSummary` | `@dataclass(frozen=True)`，与传输协议无关 |
| 领域对象 | domain | `Order`、`OrderId` | `dataclass`，包含业务行为 |
| 持久化模型 | adapters/db | `OrderRow` | SQLAlchemy 模型，只在 db 适配器内部使用 |

- 请求/响应模型 ↔ 命令/结果的转换在路由中完成；ORM 模型 ↔ 领域对象的转换在仓储中完成。转换函数与对应模型放在同一个模块里。
- 领域对象不直接作为响应返回，ORM 模型不离开 db 适配器；Pydantic 只用于接口边界和配置，不进入 domain 和 app。

## 5. 接口设计规范（HTTP API）

### 路径与方法

- 统一前缀和版本：`/api/v1`。资源名用复数名词、小写加短横线：`/api/v1/orders`、`/api/v1/orders/{order_id}/items`。
- `GET` 查询、`POST` 创建、`PUT` 整体替换、`PATCH` 部分更新、`DELETE` 删除；非增删改查的动作用子路径：`POST /api/v1/orders/{order_id}/cancel`。
- 不兼容的改动发布新版本（`/api/v2`）。

### 统一响应体

```python
# platform/api.py
class ApiResponse[T](BaseModel):
    code: str = "OK"
    message: str = "成功"
    data: T | None = None
    request_id: str = Field(serialization_alias="requestId")
```

成功和失败都返回同一结构，同时设置正确的 HTTP 状态码。

### 错误码

- 大写下划线字符串：通用错误用类别名，领域错误加领域前缀；发布后不改含义。

  | 错误码 | HTTP 状态 | 场景 |
  |---|---|---|
  | `OK` | 200 / 201 | 成功 |
  | `INVALID_ARGUMENT` | 400 | 参数校验失败（包括 Pydantic 校验错误） |
  | `UNAUTHENTICATED` | 401 | 未登录或凭证失效 |
  | `PERMISSION_DENIED` | 403 | 无权限 |
  | `NOT_FOUND` | 404 | 资源不存在 |
  | `CONFLICT` | 409 | 状态冲突、重复提交 |
  | `PAYLOAD_TOO_LARGE` | 413 | 请求体或上传文件超过上限 |
  | `RATE_LIMITED` | 429 | 请求过于频繁 |
  | `INTERNAL` | 500 | 未预期的错误 |
  | `UNAVAILABLE` | 503 | 依赖的服务暂时不可用（数据库、模型服务） |
  | `ORDER_NOT_FOUND`、`ORDER_ALREADY_PAID` | 404、409 | 领域错误示例 |

- 每个领域在 `adapters/api/errors.py` 中登记"异常 → 错误码"；`platform/api.py` 注册全局异常处理器，统一转换为响应体。未登记的异常返回 `INTERNAL`，完整堆栈只写日志。

  ```python
  # order/adapters/api/errors.py
  ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
      OrderNotFoundError: (404, "ORDER_NOT_FOUND"),
      OrderAlreadyPaidError: (409, "ORDER_ALREADY_PAID"),
  }
  ```

### 字段约定

- JSON 字段 camelCase：Pydantic 模型统一设置 `alias_generator=to_camel`，Python 代码中仍使用 snake_case。
- 时间用 RFC 3339 字符串并带时区，服务端统一使用 UTC 的 aware `datetime`。
- 金额用整数（单位：分）或 `Decimal` 字符串；ID 用字符串。
- 分页：请求参数 `page`（从 1 开始）、`pageSize`（默认 20，最大 100）；响应 `data` 为 `{"items": [], "total": 0, "page": 1, "pageSize": 20}`。
- 可能被重试的创建类接口支持 `Idempotency-Key` 请求头。
- FastAPI 自动生成的 OpenAPI 文档就是接口契约，路由和 schema 都要写 `summary` 与字段说明。

### 流式和文件下载接口（响应体的例外）

只有两类接口不套统一响应体。

**对话流**：对话接口 `POST /api/v1/conversations/{conversation_id}/messages` 返回 `text/event-stream`，不套统一响应体：

- 事件名和 data 的结构以[详细设计索引与共用约定](../design/2026-12-07-detailed-design-index.md)第 6 节为准：`turn`、`thinking`、`text`、`tool_start`、`tool_end`、`citation`、`reminder`、`done`、`error`。
- `data` 是 camelCase 的 JSON。`error` 事件的 data 为 `{code, message, requestId}`，字段与统一响应体一致，错误码同样在 `adapters/api/errors.py` 中登记。
- 流开始之前就能发现的错误（参数错误、会话不存在、未登录）仍然返回普通的统一响应体和对应 HTTP 状态码。

**文件下载**：原文件（`GET /api/v1/records/{record_id}/file`）和数据导出（`POST /api/v1/exports`）直接返回文件内容，设置 `Content-Type`、`Content-Disposition` 和 `X-Content-Type-Options: nosniff`。出错时仍返回统一响应体。

## 6. 横切关注点

**配置**：`platform/config.py` 用 pydantic-settings 定义 `Settings`，启动时加载并校验，缺少必填项立即退出；配置对象由 `create_app()` 传给需要的适配器，domain 和 app 不读取环境变量。

**日志与链路追踪**：中间件读取或生成 `X-Request-Id`，存入 `contextvars`，日志 Formatter 自动带上 `request_id`，并在响应体的 `requestId` 中返回。domain 不打日志；app 只记录关键业务事件；适配器记录外部调用的耗时和失败。

**事务**：事务边界在用例里，通过 `UnitOfWork` 端口控制；路由和仓储不调用 `commit`。一个用例一个事务，事务内不调用外部 HTTP 服务。

**依赖注入**：用例对象在 `create_app()` 中创建；FastAPI 的 `Depends` 只在 `adapters/api` 中使用，用来把用例交给路由函数。domain 和 app 中不出现 `Depends`。

**外部调用**：每个外部客户端都设置超时；只对幂等操作重试；第三方库的异常在适配器中转换为本领域的异常。

## 7. 架构守护

用 [import-linter](https://import-linter.readthedocs.io/) 把依赖规则写成配置。安装：`uv add --dev import-linter`；运行：`uv run lint-imports`（加入 CI）。在 `backend/pyproject.toml` 中加入：

```toml
[tool.importlinter]
root_package = "cicada"
include_external_packages = true

[[tool.importlinter.contracts]]
name = "领域内分层：adapters → app → domain"
type = "layers"
layers = ["adapters", "app", "domain"]
containers = [  # 每新增一个领域，在这里加一项
  "cicada.records",
  "cicada.assistant",
  "cicada.reminders",
  "cicada.notifications",
  "cicada.identity",
]

[[tool.importlinter.contracts]]
name = "domain 和 app 不依赖框架与基础设施"
type = "forbidden"
source_modules = [
  "cicada.records.domain", "cicada.records.app",
  "cicada.assistant.domain", "cicada.assistant.app",
  "cicada.reminders.domain", "cicada.reminders.app",
  "cicada.notifications.domain", "cicada.notifications.app",
  "cicada.identity.domain", "cicada.identity.app",
]
forbidden_modules = [
  "fastapi", "starlette", "sqlalchemy", "asyncpg", "pydantic",
  "openai", "httpx", "dateutil", "cicada.platform",
]

# 领域之间：domain 和 app 不 import 其它领域（适配器可以调用其它领域的用例）
[[tool.importlinter.contracts]]
name = "records 不依赖其它领域"
type = "forbidden"
source_modules = ["cicada.records.domain", "cicada.records.app"]
forbidden_modules = ["cicada.assistant", "cicada.reminders", "cicada.notifications", "cicada.identity"]

[[tool.importlinter.contracts]]
name = "assistant 不依赖其它领域"
type = "forbidden"
source_modules = ["cicada.assistant.domain", "cicada.assistant.app"]
forbidden_modules = ["cicada.records", "cicada.reminders", "cicada.notifications", "cicada.identity"]

[[tool.importlinter.contracts]]
name = "reminders 不依赖其它领域"
type = "forbidden"
source_modules = ["cicada.reminders.domain", "cicada.reminders.app"]
forbidden_modules = ["cicada.records", "cicada.assistant", "cicada.notifications", "cicada.identity"]

[[tool.importlinter.contracts]]
name = "notifications 不依赖其它领域"
type = "forbidden"
source_modules = ["cicada.notifications.domain", "cicada.notifications.app"]
forbidden_modules = ["cicada.records", "cicada.assistant", "cicada.reminders", "cicada.identity"]

[[tool.importlinter.contracts]]
name = "identity 不依赖其它领域"
type = "forbidden"
source_modules = ["cicada.identity.domain", "cicada.identity.app"]
forbidden_modules = ["cicada.records", "cicada.assistant", "cicada.reminders", "cicada.notifications"]
```

新增领域时：在 `layers` 的 `containers` 和第二个契约的 `source_modules` 里加上它，为它新建一个「不依赖其它领域」的契约，并把它加进其它领域契约的 `forbidden_modules`。

## 8. 自查清单

- [ ] 新代码放在正确的领域和层；domain 只依赖标准库。
- [ ] 业务规则写在领域对象中，而不是路由、用例或仓储中。
- [ ] Pydantic 模型、命令/结果、领域对象、ORM 模型各自独立，转换发生在适配器中。
- [ ] 新的领域异常已在 `adapters/api/errors.py` 中登记错误码。
- [ ] 接口路径、响应体、分页、字段命名符合第 5 节。
- [ ] 只有用例在控制事务；domain 和 app 中没有读取配置。
- [ ] 事务内没有调用模型或外部 HTTP；阻塞调用没有卡住事件循环。
- [ ] 没有写死模型名；没有新增定时轮询循环。
- [ ] `uv run lint-imports` 和 `uv run pytest` 通过。
