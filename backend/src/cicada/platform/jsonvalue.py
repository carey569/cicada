"""JSON 值的类型别名，jsonb 列、任务载荷、事件数据共用。"""

import json
from collections.abc import Mapping

type JsonValue = str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
"""可以原样序列化成 JSON 的值。"""


def dumps_json(value: object) -> str:
    """序列化成紧凑的 JSON 字符串；含有不能序列化的值时抛 ValueError。"""
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as err:
        raise ValueError(f"值不能序列化为 JSON: {err}") from err


def to_json_object(data: Mapping[str, object] | None) -> dict[str, JsonValue]:
    """把 Mapping 校验并转换成 JSON 对象（经过一次序列化往返，保证只含 JSON 类型）。"""
    if data is None:
        return {}
    loaded: dict[str, JsonValue] = json.loads(dumps_json(dict(data)))
    return loaded
