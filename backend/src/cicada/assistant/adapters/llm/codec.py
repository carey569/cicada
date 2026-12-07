"""``ToolCodec`` 的实现：工具参数 dataclass ↔ JSON Schema / JSON（详细设计 §5.1）。

支持的字段类型正好覆盖 7 个工具的需要：``str``、``int``、``datetime``、``Literal[...]``（字符串枚举）、
``tuple[T, ...]``，以及它们和 ``None`` / ``Omitted`` 的联合；约束用 ``app.kernel.tools`` 里的标注描述。

- 生成的 ``parameters`` 都带 ``"additionalProperties": false``，键顺序固定（前缀缓存要求每次生成完全一样）。
- 校验：JSON 不合法、类型不对、缺字段、多余字段、时间没带时区偏移都是参数错误，错误信息形如
  ``fire_at：必须带时区偏移，例如 2026-12-08T09:00:00+08:00``，作为工具结果交给模型改正。
  不擅自按某个时区解释不带偏移的时间。
- 自己实现而不用 Pydantic 生成：Pydantic 的 schema 带 ``title``、``anyOf`` 等，和 §5.2 的契约不一致。
"""

import dataclasses
import json
import re
import types
from collections.abc import Mapping
from datetime import datetime
from typing import (
    Annotated,
    Literal,
    TypeAliasType,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from cicada.assistant.app.kernel.tools import (
    Doc,
    Length,
    MaxItems,
    Nullable,
    Omitted,
    Pattern,
    Range,
    ToolArgumentError,
    ToolSpec,
)
from cicada.assistant.app.ports import ToolDefinition

TIME_EXAMPLE = "2026-12-08T09:00:00+08:00"
_NONE_TYPE = type(None)


@dataclasses.dataclass(frozen=True)
class _Field:
    name: str
    base: object
    """去掉 None / Omitted 之后的类型（可能还是 Annotated）。"""
    metadata: tuple[object, ...]
    nullable: bool
    """显式允许 null（``Nullable`` 标注），null 和「不传」含义不同。"""
    accepts_none: bool
    """类型里有 None：不传或传 null 都得到 None（没有 ``Nullable`` 时）。"""
    required: bool
    default: object


def _unwrap(tp: object, metadata: tuple[object, ...] = ()) -> tuple[object, tuple[object, ...]]:
    """去掉 ``Annotated`` 和 ``type X = ...`` 别名，收集标注。"""
    while True:
        if isinstance(tp, TypeAliasType):
            tp = tp.__value__
        elif get_origin(tp) is Annotated:
            inner, *extra = get_args(tp)
            tp, metadata = inner, (*metadata, *extra)
        else:
            return tp, metadata


def _first[T](metadata: tuple[object, ...], kind: type[T]) -> T | None:
    for item in metadata:
        if isinstance(item, kind):
            return item
    return None


def _fields(args_type: type) -> list[_Field]:
    hints = get_type_hints(args_type, include_extras=True)
    result: list[_Field] = []
    for field in dataclasses.fields(args_type):
        tp, metadata = _unwrap(hints[field.name])
        accepts_none = False
        origin = get_origin(tp)
        if origin is Union or origin is types.UnionType:
            members = [m for m in get_args(tp) if m is not _NONE_TYPE and m is not Omitted]
            accepts_none = _NONE_TYPE in get_args(tp)
            if len(members) != 1:
                raise TypeError(f"{args_type.__name__}.{field.name}：不支持的联合类型 {tp}")
            tp = members[0]
        has_default = field.default is not dataclasses.MISSING
        result.append(
            _Field(
                name=field.name,
                base=tp,
                metadata=metadata,
                nullable=_first(metadata, Nullable) is not None,
                accepts_none=accepts_none,
                required=not has_default,
                default=field.default if has_default else None,
            )
        )
    return result


# ---------------------------------------------------------------------------
# JSON Schema
# ---------------------------------------------------------------------------


def _type_schema(tp: object, metadata: tuple[object, ...]) -> dict[str, object]:
    tp, metadata = _unwrap(tp, metadata)
    schema: dict[str, object]
    if tp is str:
        schema = {"type": "string"}
    elif tp is int:
        schema = {"type": "integer"}
    elif tp is datetime:
        schema = {"type": "string", "format": "date-time"}
    elif get_origin(tp) is Literal:
        schema = {"type": "string", "enum": list(get_args(tp))}
    elif get_origin(tp) is tuple and len(get_args(tp)) == 2 and get_args(tp)[1] is Ellipsis:
        schema = {"type": "array", "items": _type_schema(get_args(tp)[0], ())}
    else:
        raise TypeError(f"工具参数不支持的类型：{tp}")
    pattern = _first(metadata, Pattern)
    if pattern is not None:
        schema["pattern"] = pattern.regex
    length = _first(metadata, Length)
    if length is not None:
        if length.min is not None:
            schema["minLength"] = length.min
        if length.max is not None:
            schema["maxLength"] = length.max
    bounds = _first(metadata, Range)
    if bounds is not None:
        if bounds.min is not None:
            schema["minimum"] = bounds.min
        if bounds.max is not None:
            schema["maximum"] = bounds.max
    max_items = _first(metadata, MaxItems)
    if max_items is not None:
        schema["maxItems"] = max_items.count
    return schema


def _field_schema(field: _Field) -> dict[str, object]:
    schema = _type_schema(field.base, field.metadata)
    if field.nullable:
        schema["type"] = [schema["type"], "null"]
    if not field.required and field.default is not None and not isinstance(field.default, Omitted):
        schema["default"] = field.default
    doc = _first(field.metadata, Doc)
    if doc is not None:
        schema["description"] = doc.text
    return schema


def parameters_schema(args_type: type) -> dict[str, object]:
    """参数 dataclass → JSON Schema（``type: object``，``additionalProperties: false``）。"""
    fields = _fields(args_type)
    schema: dict[str, object] = {
        "type": "object",
        "properties": {f.name: _field_schema(f) for f in fields},
    }
    required = [f.name for f in fields if f.required]
    if required:
        schema["required"] = required
    schema["additionalProperties"] = False
    return schema


# ---------------------------------------------------------------------------
# 校验与转换
# ---------------------------------------------------------------------------


class _Invalid(Exception):  # noqa: N818  内部控制流
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _convert(tp: object, metadata: tuple[object, ...], value: object) -> object:
    tp, metadata = _unwrap(tp, metadata)
    if tp is str:
        if not isinstance(value, str):
            raise _Invalid("必须是字符串")
        _check_text(value, metadata)
        return value
    if tp is int:
        number = _as_int(value)
        bounds = _first(metadata, Range)
        if bounds is not None:
            if bounds.min is not None and number < bounds.min:
                raise _Invalid(f"不能小于 {bounds.min}")
            if bounds.max is not None and number > bounds.max:
                raise _Invalid(f"不能大于 {bounds.max}")
        return number
    if tp is datetime:
        return _as_datetime(value)
    if get_origin(tp) is Literal:
        choices = get_args(tp)
        if value not in choices:
            raise _Invalid(f"只能是 {'、'.join(str(c) for c in choices)} 之一")
        return value
    if get_origin(tp) is tuple:
        if not isinstance(value, list):
            raise _Invalid("必须是数组")
        max_items = _first(metadata, MaxItems)
        if max_items is not None and len(value) > max_items.count:
            raise _Invalid(f"最多 {max_items.count} 项")
        item_type = get_args(tp)[0]
        items: list[object] = []
        for index, item in enumerate(value):
            try:
                items.append(_convert(item_type, (), item))
            except _Invalid as err:
                raise _Invalid(f"第 {index + 1} 项{err.message}") from err
        return tuple(items)
    raise _Invalid(f"不支持的类型 {tp}")  # pragma: no cover  定义工具时就会报错


def _check_text(value: str, metadata: tuple[object, ...]) -> None:
    length = _first(metadata, Length)
    if length is not None:
        if length.min is not None and len(value) < length.min:
            raise _Invalid("不能为空" if length.min == 1 else f"至少 {length.min} 个字")
        if length.max is not None and len(value) > length.max:
            raise _Invalid(f"不能超过 {length.max} 个字")
    pattern = _first(metadata, Pattern)
    if pattern is not None and re.search(pattern.regex, value) is None:
        raise _Invalid(f"格式不对，需要匹配 {pattern.regex}")


def _as_int(value: object) -> int:
    if isinstance(value, bool):
        raise _Invalid("必须是整数")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise _Invalid("必须是整数")


def _as_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise _Invalid(f"必须是带时区偏移的 ISO 8601 时间字符串，例如 {TIME_EXAMPLE}")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as err:
        raise _Invalid(f"不是合法的时间，应写成 ISO 8601，例如 {TIME_EXAMPLE}") from err
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise _Invalid(f"必须带时区偏移，例如 {TIME_EXAMPLE}")
    return parsed


def parse_arguments(args_type: type, raw_arguments: str) -> object:
    """解析并校验模型给的参数字符串。

    Raises:
        ToolArgumentError: 参数不合法（列出全部问题）。
    """
    raw = raw_arguments.strip() or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as err:
        raise ToolArgumentError(f"参数不是合法的 JSON：{err.msg}") from err
    if not isinstance(data, Mapping):
        raise ToolArgumentError("参数必须是 JSON 对象")
    fields = _fields(args_type)
    known = {f.name for f in fields}
    problems = [f"{key}：没有这个参数" for key in data if key not in known]
    values: dict[str, object] = {}
    for field in fields:
        if field.name not in data:
            if field.required:
                problems.append(f"{field.name}：必填")
            continue
        value = data[field.name]
        if value is None:
            if field.nullable or (field.accepts_none and not field.required):
                values[field.name] = None
            else:
                problems.append(f"{field.name}：不能为 null")
            continue
        try:
            values[field.name] = _convert(field.base, field.metadata, value)
        except _Invalid as err:
            problems.append(f"{field.name}：{err.message}")
    if problems:
        raise ToolArgumentError(problems)
    return args_type(**values)


class DataclassToolCodec:
    """``ToolCodec``：按参数 dataclass 生成 JSON Schema、校验参数。"""

    def definition(self, spec: ToolSpec) -> ToolDefinition:
        """工具定义（``parameters`` 是 JSON Schema）。"""
        return ToolDefinition(
            name=spec.name,
            description=spec.description,
            parameters=parameters_schema(spec.args_type),
        )

    def parse(self, spec: ToolSpec, raw_arguments: str) -> object:
        """解析参数。

        Raises:
            ToolArgumentError: 参数不合法。
        """
        return parse_arguments(spec.args_type, raw_arguments)
