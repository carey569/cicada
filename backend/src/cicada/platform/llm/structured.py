"""结构化输出的共用部分（模型层详细设计 §6.4）：提示词里的 schema 说明、输出校验、样例生成。

DeepSeek 只支持 ``response_format = json_object``：把 schema 和示例写进最后一条 system 消息
→ JSON 模式 → Pydantic 校验 → 不合格时带上错误说明重试一次。
"""

import json
import types
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import annotated_types
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

from cicada.platform.llm.types import (
    AssistantMessage,
    ChatRequest,
    ChatResult,
    Message,
    SystemMessage,
    TextPart,
    UserMessage,
)

ERROR_SUMMARY_LIMIT = 500
EMPTY_OUTPUT_MARK = "（空）"
_TITLE_CHARS = 20
_SUMMARY_CHARS = 100
_TEXT_CHARS = 20
_FALLBACK_TEXT = "（模拟）"


# ---------------------------------------------------------------------------
# 提示词
# ---------------------------------------------------------------------------


def _compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def example_json(schema: type[BaseModel]) -> str | None:
    """schema 的示例 JSON：优先用 ``json_example()`` 类方法，没有时自动生成一个合法样例。"""
    factory = getattr(schema, "json_example", None)
    if callable(factory):
        example = factory()
        if isinstance(example, BaseModel):
            return _compact(example.model_dump(mode="json", by_alias=True))
        if isinstance(example, str):
            return example
        return _compact(example)
    try:
        sample = sample_instance(schema)
    except (ValidationError, TypeError, ValueError):
        return None
    return _compact(sample.model_dump(mode="json", by_alias=True))


def json_instructions(schema: type[BaseModel]) -> str:
    """追加在 system 消息末尾的说明（含「JSON」字样、schema 和示例）。"""
    lines = [
        "只输出一个 JSON 对象，不要输出其它文字。JSON 必须符合下面的 JSON Schema：",
        _compact(schema.model_json_schema()),
    ]
    example = example_json(schema)
    if example is not None:
        lines += ["示例：", example]
    return "\n".join(lines)


def with_json_instructions(req: ChatRequest, schema: type[BaseModel]) -> ChatRequest:
    """在最后一条 system 消息后追加 schema 说明（没有 system 消息时在开头插入一条），切到 JSON 模式。"""
    instructions = json_instructions(schema)
    messages = list(req.messages)
    last_system = max(
        (i for i, m in enumerate(messages) if isinstance(m, SystemMessage)), default=None
    )
    if last_system is None:
        messages.insert(0, SystemMessage(instructions))
    else:
        current = messages[last_system]
        assert isinstance(current, SystemMessage)  # noqa: S101  上面按类型找到的
        messages[last_system] = SystemMessage(f"{current.content}\n\n{instructions}")
    return ChatRequest(
        messages=tuple(messages),
        tools=(),
        tool_choice="none",
        response_format="json_object",
        max_output_tokens=req.max_output_tokens,
    )


def retry_request(req: ChatRequest, previous: ChatResult, problem: str) -> ChatRequest:
    """重试请求：原消息后追加「上次的输出」和「哪里不合格」两条。"""
    raw = previous.message.content or ""
    summary = problem[:ERROR_SUMMARY_LIMIT]
    extra: tuple[Message, ...] = (
        AssistantMessage(
            content=raw if raw.strip() else EMPTY_OUTPUT_MARK,
            reasoning_content=previous.message.reasoning_content,
        ),
        UserMessage(f"上次的输出不合格：{summary}。只输出修正后的 JSON 对象。"),
    )
    return ChatRequest(
        messages=req.messages + extra,
        tools=req.tools,
        tool_choice=req.tool_choice,
        response_format=req.response_format,
        max_output_tokens=req.max_output_tokens,
    )


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def parse_output[M: BaseModel](result: ChatResult, schema: type[M]) -> tuple[M | None, str]:
    """校验一次输出；合格时返回 (实例, "")，否则返回 (None, 错误说明)。"""
    if result.finish_reason == "length":
        return None, "输出被截断（超过了最大输出长度）"
    content = result.message.content or ""
    if not content.strip():
        return None, "输出是空的"
    try:
        loaded = json.loads(content)
    except json.JSONDecodeError as err:
        return None, f"不是合法的 JSON：{err}"
    try:
        return schema.model_validate(loaded), ""
    except ValidationError as err:
        details = "; ".join(
            f"{'.'.join(str(p) for p in e.get('loc', ())) or '(根)'}: {e.get('msg', '')}"
            for e in err.errors()
        )
        return None, f"不符合 JSON Schema：{details}"


# ---------------------------------------------------------------------------
# 样例生成（结构化提示的示例、fake provider 的输出）
# ---------------------------------------------------------------------------


def last_user_text(messages: Sequence[Message]) -> str:
    """最后一条用户消息的文字（多段内容时拼接文字部分）。"""
    for message in reversed(messages):
        if isinstance(message, UserMessage):
            if isinstance(message.content, str):
                return message.content
            return "".join(p.text for p in message.content if isinstance(p, TextPart))
    return ""


def _excerpt(text: str, limit: int, metadata: Sequence[Any] = ()) -> str:
    flat = " ".join(text.split()) or _FALLBACK_TEXT
    max_len = limit
    min_len = 0
    for item in metadata:
        if isinstance(item, annotated_types.MaxLen):
            max_len = min(max_len, item.max_length)
        if isinstance(item, annotated_types.MinLen):
            min_len = max(min_len, item.min_length)
    result = flat[:max_len]
    if len(result) < min_len:
        result = result + "。" * (min_len - len(result))
    return result


def _number(metadata: Sequence[Any], kind: type[int] | type[float]) -> int | float:
    value: float = 0
    for item in metadata:
        if isinstance(item, annotated_types.Ge) and value < item.ge:  # type: ignore[operator]  # 数值约束
            value = float(item.ge)  # type: ignore[arg-type]  # 数值约束
        if isinstance(item, annotated_types.Gt) and value <= item.gt:  # type: ignore[operator]  # 数值约束
            value = float(item.gt) + 1  # type: ignore[arg-type]  # 数值约束
    return int(value) if kind is int else value


def _accepts_str(tp: Any) -> bool:
    if tp is str:
        return True
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        return any(_accepts_str(a) for a in get_args(tp))
    if origin is Annotated:
        return _accepts_str(get_args(tp)[0])
    return False


def _sample_type(tp: Any, metadata: Sequence[Any], name: str, text: str, now: datetime) -> Any:
    origin = get_origin(tp)
    args = get_args(tp)
    if tp is None or tp is type(None):
        return None
    if origin is Annotated:
        return _sample_type(args[0], [*metadata, *args[1:]], name, text, now)
    if origin in (Union, types.UnionType):
        if type(None) in args:
            return None
        return _sample_type(args[0], metadata, name, text, now)
    if origin is Literal:
        return args[0]
    if origin is not None:
        if isinstance(origin, type) and issubclass(origin, Mapping):
            return {}
        if isinstance(origin, type) and issubclass(origin, (Sequence, set, frozenset)):
            return []
        return None
    if isinstance(tp, type):
        if issubclass(tp, BaseModel):
            return _sample_fields(tp, text, now)
        if issubclass(tp, Enum):
            return next(iter(tp)).value
        if tp is bool:
            return False
        if issubclass(tp, int):
            return _number(metadata, int)
        if issubclass(tp, (float, Decimal)):
            return _number(metadata, float)
        if issubclass(tp, str):
            return _excerpt(text, _TEXT_CHARS, metadata)
        if issubclass(tp, datetime):
            return now.isoformat()
        if issubclass(tp, date):
            return now.date().isoformat()
        if issubclass(tp, Mapping):
            return {}
        if issubclass(tp, (list, tuple, set, frozenset)):
            return []
    return None


def _sample_field(name: str, info: FieldInfo, text: str, now: datetime) -> Any:
    lowered = name.lower()
    if lowered in ("title", "summary") and _accepts_str(info.annotation):
        limit = _TITLE_CHARS if lowered == "title" else _SUMMARY_CHARS
        return _excerpt(text, limit, info.metadata)
    if not info.is_required():
        return info.get_default(call_default_factory=True)
    return _sample_type(info.annotation, info.metadata, name, text, now)


def _sample_fields(schema: type[BaseModel], text: str, now: datetime) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for name, info in schema.model_fields.items():
        key = info.alias if isinstance(info.alias, str) and info.alias else name
        if isinstance(info.validation_alias, str):
            key = info.validation_alias
        data[key] = _sample_field(name, info, text, now)
    return data


def sample_instance[M: BaseModel](
    schema: type[M], text: str = "", now: datetime | None = None
) -> M:
    """按 schema 生成一个合法实例。

    规则：名为 title / summary 的字符串字段取 ``text`` 的前若干字；有默认值的用默认值；
    可选字段 None；其它字符串取 ``text`` 的前 20 字；数字取 0（满足 ge/gt 约束）；布尔 false；
    列表、字典为空；Literal / 枚举取第一个值；嵌套模型递归生成。

    Raises:
        pydantic.ValidationError: 生成的数据仍然不满足 schema（例如列表有最小长度）。
    """
    moment = now or datetime.now(UTC)
    return schema.model_validate(_sample_fields(schema, text, moment))
