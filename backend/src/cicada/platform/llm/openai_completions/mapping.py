"""中性消息 → OpenAI 协议的 dict，以及请求参数的组装（模型层详细设计 §6.1、§6.2）。

- 消息用普通 dict 组装。``reasoning_content`` 不在 SDK 的类型定义里，但 SDK 会把 dict 原样发出。
- provider 的 ``reasoning_passback = true`` 时，历史里每一条带 ``reasoning_content`` 的助手消息都原样带上
  （DeepSeek 思考模式下带工具的对话必须回传，否则 400；不带工具时它忽略这个字段）。
- 不发送 ``temperature``、``top_p`` 等采样参数。
"""

import base64
from typing import Any

from cicada.platform.llm.config import ChatRoleConfig, ProviderConfig
from cicada.platform.llm.types import (
    AssistantMessage,
    ChatRequest,
    ImagePart,
    Message,
    SystemMessage,
    TextPart,
    ToolMessage,
    ToolSpec,
    UserMessage,
)


def image_data_url(part: ImagePart) -> str:
    """``data:<mime>;base64,<...>``。"""
    return f"data:{part.mime};base64,{base64.b64encode(part.data).decode('ascii')}"


def _user_content(message: UserMessage) -> str | list[dict[str, Any]]:
    if isinstance(message.content, str):
        return message.content
    parts: list[dict[str, Any]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append({"type": "text", "text": part.text})
        else:
            image_url: dict[str, Any] = {"url": image_data_url(part)}
            if part.detail is not None:
                image_url["detail"] = part.detail
            parts.append({"type": "image_url", "image_url": image_url})
    return parts


def to_openai_message(message: Message, *, reasoning_passback: bool) -> dict[str, Any]:
    """一条中性消息 → OpenAI 协议的 dict。"""
    if isinstance(message, SystemMessage):
        return {"role": "system", "content": message.content}
    if isinstance(message, UserMessage):
        return {"role": "user", "content": _user_content(message)}
    if isinstance(message, ToolMessage):
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
    assert isinstance(message, AssistantMessage)  # noqa: S101  Message 的最后一种
    result: dict[str, Any] = {"role": "assistant", "content": message.content or ""}
    if message.tool_calls:
        result["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in message.tool_calls
        ]
    if reasoning_passback and message.reasoning_content:
        result["reasoning_content"] = message.reasoning_content
    return result


def strict_schema_problems(schema: object, path: str = "$") -> list[str]:
    """检查 JSON Schema 是否满足 DeepSeek 严格模式的要求，返回不满足的地方。

    要求：每个对象 ``additionalProperties: false`` 且所有属性都在 ``required`` 里；
    不支持字符串的 ``minLength`` / ``maxLength`` 和数组的 ``minItems`` / ``maxItems``。
    """
    if not isinstance(schema, dict):
        return []
    problems: list[str] = []
    if schema.get("type") == "object" or "properties" in schema:
        if schema.get("additionalProperties") is not False:
            problems.append(f"{path}: 对象必须设置 additionalProperties: false")
        properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        missing = [name for name in properties if name not in required]
        if missing:
            problems.append(f"{path}: 属性 {missing} 必须都在 required 里")
        for name, sub in properties.items():
            problems += strict_schema_problems(sub, f"{path}.{name}")
    for keyword in ("minLength", "maxLength", "minItems", "maxItems"):
        if keyword in schema:
            problems.append(f"{path}: 严格模式不支持 {keyword}")
    if "items" in schema:
        problems += strict_schema_problems(schema["items"], f"{path}[]")
    for keyword in ("anyOf", "oneOf", "allOf"):
        for i, sub in enumerate(schema.get(keyword) or []):
            problems += strict_schema_problems(sub, f"{path}.{keyword}[{i}]")
    for name, sub in (schema.get("$defs") or {}).items():
        problems += strict_schema_problems(sub, f"{path}.$defs.{name}")
    return problems


def tool_to_openai(tool: ToolSpec, *, strict: bool) -> dict[str, Any]:
    """工具定义 → OpenAI 协议（严格模式由调用方先做 schema 检查）。"""
    function: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.parameters,
    }
    if strict:
        function["strict"] = True
    return {"type": "function", "function": function}


def build_params(
    req: ChatRequest, role: ChatRoleConfig, provider: ProviderConfig, *, stream: bool
) -> dict[str, Any]:
    """组装 ``chat.completions.create`` 的参数。"""
    spec = provider.models[role.model]
    params: dict[str, Any] = {
        "model": role.model,
        "messages": [
            to_openai_message(m, reasoning_passback=provider.reasoning_passback)
            for m in req.messages
        ],
        provider.max_tokens_field: req.max_output_tokens or role.max_output_tokens,
    }
    if stream:
        params["stream"] = True
        params["stream_options"] = {"include_usage": True}
    if req.tools:
        params["tools"] = [
            tool_to_openai(t, strict=spec.capabilities.strict_tools) for t in req.tools
        ]
        params["tool_choice"] = req.tool_choice
    if req.response_format == "json_object":
        params["response_format"] = {"type": "json_object"}
    if provider.thinking_style == "deepseek":
        params["extra_body"] = {"thinking": {"type": "enabled" if role.thinking else "disabled"}}
        if role.thinking and role.effort:
            params["reasoning_effort"] = role.effort
    return params
