# Python 编码规范

- 作者：project-init 初始化生成
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：已定稿

本规范适用于 cicada 的全部 Python 代码。格式和大部分代码质量问题由 Ruff 检查（配置见 `ruff.toml`），类型由 mypy 严格模式检查（配置见 `mypy.ini`）。本文重点说明工具查不出来、需要人和 AI 自觉遵守的部分，并给出理由。

规范依据：[PEP 8](https://peps.python.org/pep-0008/)、[PEP 257](https://peps.python.org/pep-0257/)、[PEP 484](https://peps.python.org/pep-0484/)、[Google Python Style Guide](https://google.github.io/styleguide/pyguide.html)。冲突时以本文为准，本文未提及的参照 Google 指南。

## 1. 工具链

| 工具 | 用途 | 配置 | 命令 |
|---|---|---|---|
| uv | 虚拟环境与依赖管理 | `pyproject.toml`、`uv.lock` | `uv sync` |
| Ruff | 格式化 + lint | `ruff.toml` | `uv run ruff format .`、`uv run ruff check .` |
| mypy | 类型检查（strict） | `mypy.ini` | `uv run mypy src` |
| pytest | 测试 | — | `uv run pytest` |
| import-linter | 架构守护：检查依赖方向 | `pyproject.toml` 的 `[tool.importlinter]` | `uv run lint-imports` |

- Python 版本：3.12 及以上（与 `ruff.toml` 的 `target-version`、`mypy.ini` 的 `python_version` 保持一致，升级时三处一起改）。
- 提交前格式化、lint、类型检查、测试都要通过，CI 中执行同样的命令。
- 依赖只通过 `uv add` 增加，`uv.lock` 必须提交；不用 `pip install` 往环境里直接装包，否则别人复现不了环境。
- 需要豁免某条规则时，就近写 `# noqa: <规则码>  原因` 或 `# type: ignore[<错误码>]  原因`，不写裸 `# noqa`。

## 2. 项目结构

目录结构、分层、依赖方向、对象转换和接口设计见 [代码架构规范](./2026-12-07-backend-architecture.md)。本文只约束模块内代码的写法。

## 3. 命名

| 对象 | 风格 | 示例 |
|---|---|---|
| 模块、包 | 小写，必要时下划线 | `order_service.py` |
| 函数、方法、变量 | snake_case | `calculate_total()` |
| 类、异常 | PascalCase，异常以 `Error` 结尾 | `OrderService`、`PaymentError` |
| 常量 | UPPER_SNAKE_CASE | `MAX_RETRY_COUNT` |
| 内部使用 | 单下划线前缀 | `_parse_header()` |

- 布尔变量和返回布尔的函数用 `is_`、`has_`、`can_` 开头。
- 不用单字母变量名，循环计数和推导式中的短变量除外。
- 不用双下划线前缀（名称改写）来"隐藏"属性，单下划线已足够表达"内部使用"。

## 4. 类型注解

- 所有函数的参数和返回值都写类型注解，包括返回 `None` 的函数。类型注解是函数契约，也是 mypy 能发现问题的前提。
- 使用内置泛型和新语法：`list[str]`、`dict[str, int]`、`str | None`，不用 `typing.List`、`Optional`。
- 参数类型尽量宽（`Sequence[str]`、`Mapping[str, int]`），返回类型尽量具体（`list[str]`）。
- 不用 `Any` 逃避检查。外部数据（JSON、HTTP 响应、配置）在进入系统时用 pydantic 等工具校验并转换成明确的类型。
- 结构化数据用 `@dataclass(frozen=True)` 或 pydantic 模型，不在模块间传递字段含义靠猜的 `dict`。

## 5. 函数与类

- 不用可变对象作默认参数：

  ```python
  # 错误：所有调用共享同一个列表
  def add_item(item: str, items: list[str] = []) -> list[str]: ...


  # 正确
  def add_item(item: str, items: list[str] | None = None) -> list[str]:
      if items is None:
          items = []
      ...
  ```

- 参数较多（超过 5 个）时，用关键字参数（`def f(a, *, b, c)`）或封装成 dataclass。
- 优先用函数和模块组织代码；只有需要维护状态或多态时才写类。
- 不在模块顶层执行有副作用的代码（连接数据库、读文件），放进函数，由入口显式调用。

## 6. 异常处理

- 捕获具体的异常类型，`try` 块只包住可能出错的那几行。
- 不写裸 `except:`，不用 `except Exception: pass` 静默吞掉错误——问题会在更远的地方以更难排查的方式出现。
- 转换异常时用 `from` 保留原始原因：

  ```python
  try:
      config = json.loads(raw)
  except json.JSONDecodeError as err:
      raise ConfigError(f"配置文件格式错误: {path}") from err
  ```

- 业务错误定义自己的异常类，继承自项目的基础异常类，便于上层统一处理。
- 对外接口在边界处把异常转换成错误码和用户可读信息，不把堆栈返回给调用方。

## 7. 资源与路径

- 文件、网络连接、锁、数据库会话用 `with` 管理，保证异常时也能释放。
- 路径操作用 `pathlib.Path`：`Path(base) / "data" / "input.csv"`，不拼接字符串。
- 读写文本文件显式指定编码：`path.read_text(encoding="utf-8")`，避免在不同系统上行为不一致。

## 8. 日志

- 每个模块：`logger = logging.getLogger(__name__)`；日志的格式和级别只在程序入口配置一次。
- 不用 `print` 输出运行信息（Ruff T20 会检查），命令行工具的用户输出除外。
- 日志参数用 `%s` 占位，不用 f-string：`logger.info("处理订单 %s", order_id)`。只有日志级别启用时才会格式化，也便于日志系统按模板聚合。
- 记录异常用 `logger.exception(...)`（在 `except` 块中），会自动带上堆栈。
- 不记录密码、token、身份证号、手机号等敏感信息。

## 9. 文档字符串与注释

- 公开的模块、类、函数写 docstring，使用 Google 风格：

  ```python
  def calculate_discount(amount: Decimal, level: MemberLevel) -> Decimal:
      """根据会员等级计算折扣金额。

      Args:
          amount: 订单原始金额，必须为非负数。
          level: 会员等级。

      Returns:
          折扣金额，不超过原始金额。

      Raises:
          ValueError: amount 为负数时。
      """
  ```

- 注释解释"为什么"，不复述代码在"做什么"。
- 金额计算用 `decimal.Decimal`，不用 `float`。

## 10. 测试

- 使用 pytest，测试放 `tests/`，目录结构与 `src/` 对应，文件名 `test_*.py`。
- 测试函数名描述行为：`test_库存不足时拒绝下单` 或 `test_rejects_order_when_out_of_stock`。
- 准备工作用 fixture，共享 fixture 放 `conftest.py`；多组输入用 `@pytest.mark.parametrize`。
- 外部依赖（网络、数据库、当前时间）通过参数注入或 `monkeypatch` 替换，单元测试不访问真实服务。

## 11. 安全与依赖

- 新增依赖前确认：是否活跃维护、许可证是否允许、标准库能否替代。
- 不对外部输入使用 `eval`、`exec`、`pickle.loads`；执行子进程用参数列表，不用 `shell=True`。
- SQL 一律用参数化查询。
- 密钥、密码从环境变量读取，`.env` 不提交，提供 `.env.example` 说明需要哪些变量。
