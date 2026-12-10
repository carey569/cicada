"""工具的定义方式（详细设计 §5.1）：参数是 frozen dataclass，用本模块的标注描述约束；
``ToolCodec``（实现在 ``adapters/llm``）负责转成 JSON Schema 并校验参数，app 层不引入 Pydantic。

工具注册表在启动时冻结：工具顺序就是注册顺序，并计算 ``tools_digest``（工具定义 JSON 按键排序后的
sha256），写进每个轮次，以后重放历史请求时可以发现工具定义已经变了。
"""

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, Protocol

from ...domain.model import CitationRef, ReminderRef
from ..ports import ToolDefinition

if TYPE_CHECKING:
    from .context import TurnContext


# ---------------------------------------------------------------------------
# 参数标注
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Doc:
    """字段说明（JSON Schema 的 ``description``）。"""

    text: str


@dataclass(frozen=True)
class Length:
    """字符串长度范围（``minLength`` / ``maxLength``）。"""

    min: int | None = None
    max: int | None = None


@dataclass(frozen=True)
class Range:
    """整数范围（``minimum`` / ``maximum``）。"""

    min: int | None = None
    max: int | None = None


@dataclass(frozen=True)
class Pattern:
    """字符串正则（``pattern``）。"""

    regex: str


@dataclass(frozen=True)
class MaxItems:
    """数组最多几项（``maxItems``）。"""

    count: int


@dataclass(frozen=True)
class Nullable:
    """可以显式传 null（JSON Schema 的类型写成 ``[T, "null"]``），null 和「不传」含义不同。"""


class Omitted(Enum):
    """「没有传这个字段」的标记，配合 ``Nullable`` 使用。"""

    OMITTED = "OMITTED"


OMITTED = Omitted.OMITTED


# ---------------------------------------------------------------------------
# 结果与错误
# ---------------------------------------------------------------------------


class ToolArgumentError(ValueError):
    """参数不合法（JSON 不合法、类型不对、缺字段、时间没带时区）；作为 ``INVALID_ARGUMENT`` 交给模型。"""

    def __init__(self, messages: list[str] | str) -> None:
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__("；".join(self.messages))


class ToolDomainError(Exception):
    """被调用领域报告的业务错误（如 ``REMINDER_IN_PAST``），原样作为工具错误结果交给模型改正。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ContentSource(StrEnum):
    """工具结果里带进上下文的内容来自哪里（决定还能不能联网发送，见 ``ExternalSendGuardHook``）。"""

    PRIVATE = "private"
    """用户的记录内容。"""
    EXTERNAL = "external"
    """外部来源的内容：网页、文件、图片识别出的文字，联网搜索结果；可能夹带诱导模型的「指令」。"""


@dataclass(frozen=True)
class ToolResult:
    """工具执行结果。

    Attributes:
        payload: 写进 ``role=tool`` 消息的 JSON 对象。
        ok: 是否成功。
        error_code: 失败时的错误码（``INVALID_ARGUMENT``、``TOOL_FAILED``、领域错误码……）。
        records: 结果里出现的记录（供 citation 补全标题和片段）。
        reminder_changes: 创建或修改的提醒（产出 ``reminder`` 事件）。
        sources: 结果里的内容来自哪里（写进工具消息的 ``meta.sources``）。
        duration_ms: 执行耗时（由循环填写）。
    """

    payload: Mapping[str, object]
    ok: bool = True
    error_code: str | None = None
    records: tuple[CitationRef, ...] = ()
    reminder_changes: tuple[ReminderRef, ...] = ()
    sources: frozenset[ContentSource] = frozenset()
    duration_ms: int = 0

    @classmethod
    def error(cls, code: str, message: str) -> "ToolResult":
        """错误结果 ``{"error": code, "message": message}``。"""
        return cls(payload={"error": code, "message": message}, ok=False, error_code=code)


class ToolPermission(StrEnum):
    """权限级别。"""

    READ = "read"
    """只读：同一步里并发执行。"""
    WRITE_OWN = "write_own"
    """改用户自己的数据：按原顺序逐个执行。"""
    EXTERNAL = "external"
    """把参数发给外部服务（联网搜索）：同一步里并发执行；可能泄露数据时由 ``ExternalSendGuardHook`` 拒绝。"""
    HIGH_RISK = "high_risk"
    """需要用户批准（Phase 4）；Phase 0 一律拒绝。"""


type ToolHandler = Callable[["TurnContext", object], Awaitable[ToolResult]]
type ToolLabel = Callable[[object | None], str]


@dataclass(frozen=True)
class ToolSpec:
    """一个工具。

    Attributes:
        name: 工具名（模型看到的）。
        description: 给模型的说明。
        args_type: 参数 dataclass。
        permission: 权限级别。
        label: 给人看的进度说明（参数解析失败时传入 None）。
        handler: 执行；参数已经过 ``ToolCodec`` 校验并转换成 ``args_type`` 的实例。
    """

    name: str
    description: str
    args_type: type
    permission: ToolPermission
    label: ToolLabel
    handler: ToolHandler


def make_tool[A](
    *,
    name: str,
    description: str,
    args_type: type[A],
    permission: ToolPermission,
    label: Callable[[A], str],
    fallback_label: str,
    handler: Callable[["TurnContext", A], Awaitable[ToolResult]],
) -> ToolSpec:
    """用带类型的 label / handler 构造 ``ToolSpec``（运行时检查参数类型）。"""

    def _label(args: object | None) -> str:
        return label(args) if isinstance(args, args_type) else fallback_label

    async def _handle(turn: "TurnContext", args: object) -> ToolResult:
        if not isinstance(args, args_type):
            raise ToolArgumentError(f"参数类型不对：需要 {args_type.__name__}")
        return await handler(turn, args)

    return ToolSpec(
        name=name,
        description=description,
        args_type=args_type,
        permission=permission,
        label=_label,
        handler=_handle,
    )


class ToolCodec(Protocol):
    """参数 dataclass ↔ JSON Schema / JSON。"""

    def definition(self, spec: ToolSpec) -> ToolDefinition:
        """生成 OpenAI 格式里 ``function`` 的内容：名字、说明、参数 JSON Schema。"""
        ...

    def parse(self, spec: ToolSpec, raw_arguments: str) -> object:
        """解析并校验模型给的参数字符串，返回 ``spec.args_type`` 的实例。

        Raises:
            ToolArgumentError: 参数不合法。
        """
        ...


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def tools_digest(definitions: tuple[ToolDefinition, ...]) -> str:
    """工具定义 JSON（按键排序）的 sha256。"""
    payload = [
        {"name": d.name, "description": d.description, "parameters": d.parameters}
        for d in definitions
    ]
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


class ToolRegistry:
    """工具注册表：名字唯一，顺序固定，启动完成后冻结。"""

    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._definitions: tuple[ToolDefinition, ...] | None = None
        self._digest = ""

    def register(self, spec: ToolSpec) -> None:
        """注册一个工具。

        Raises:
            ValueError: 名字重复，或者已经冻结。
        """
        if self._definitions is not None:
            raise ValueError("工具注册表已经冻结，运行期不能再增减工具")
        if spec.name in self._specs:
            raise ValueError(f"工具名重复：{spec.name}")
        self._specs[spec.name] = spec

    def freeze(self, codec: ToolCodec) -> None:
        """冻结：生成全部工具定义（固定顺序）并计算摘要。"""
        if self._definitions is None:
            self._definitions = tuple(codec.definition(s) for s in self._specs.values())
            self._digest = tools_digest(self._definitions)

    @property
    def frozen(self) -> bool:
        """是否已冻结。"""
        return self._definitions is not None

    def get(self, name: str) -> ToolSpec | None:
        """按名字取。"""
        return self._specs.get(name)

    def names(self) -> list[str]:
        """全部工具名（注册顺序）。"""
        return list(self._specs)

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        """全部工具定义（冻结后可用）。"""
        if self._definitions is None:
            raise RuntimeError("工具注册表还没有冻结")
        return self._definitions

    @property
    def digest(self) -> str:
        """工具定义的 sha256（冻结后可用）。"""
        if self._definitions is None:
            raise RuntimeError("工具注册表还没有冻结")
        return self._digest
