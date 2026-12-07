"""把流式增量拼成完整消息（模型层详细设计 §6.3），以及非流式响应的解析。

DeepSeek 流式返回的每个 chunk 里，``choices[0].delta`` 可能包含 ``reasoning_content``（思考，先于正文）、
``content``（正文）、``tool_calls``（工具调用的片段）。工具调用按 ``index`` 分片到达：同一个 ``index``
的第一片带 ``id`` 和 ``function.name``，之后只有 ``function.arguments`` 的片段，需要拼接。
极少数兼容服务不给 ``index``：按 ``id`` 归并，``id`` 也没有时按出现顺序编号。
"""

import logging
from dataclasses import dataclass, field
from typing import Any

from cicada.platform.llm.types import (
    AssistantMessage,
    ChatEvent,
    FinishReason,
    ReasoningDelta,
    TextDelta,
    ToolCall,
    ToolCallReady,
    ToolCallStarted,
    Usage,
)

logger = logging.getLogger(__name__)

_KNOWN_FINISH_REASONS: dict[str, FinishReason] = {
    "stop": "stop",
    "tool_calls": "tool_calls",
    "length": "length",
    "content_filter": "content_filter",
}


def normalize_finish_reason(raw: str | None) -> FinishReason:
    """``stop``、``tool_calls``、``length``、``content_filter`` 照搬，其它记 ``other`` 并写日志。"""
    if raw in _KNOWN_FINISH_REASONS:
        return _KNOWN_FINISH_REASONS[raw]
    if raw is not None:
        logger.warning("未知的 finish_reason：%s", raw)
    return "other"


def extra_field(obj: object, name: str) -> Any:
    """读 SDK 模型上不在类型定义里的字段（如 ``reasoning_content``、``prompt_cache_hit_tokens``）。"""
    extra = getattr(obj, "model_extra", None)
    if isinstance(extra, dict) and name in extra:
        return extra[name]
    return getattr(obj, name, None)


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def usage_from_openai(raw: object) -> Usage:
    """OpenAI 协议的 usage → 中性 ``Usage``。

    ``cache_hit_tokens`` 取 DeepSeek 的 ``prompt_cache_hit_tokens``，没有时取
    ``prompt_tokens_details.cached_tokens``；``reasoning_tokens`` 取
    ``completion_tokens_details.reasoning_tokens``（有才有）。
    """
    if raw is None:
        return Usage()
    hit = _int_or_none(extra_field(raw, "prompt_cache_hit_tokens"))
    if hit is None:
        details = getattr(raw, "prompt_tokens_details", None)
        hit = _int_or_none(getattr(details, "cached_tokens", None))
    completion_details = getattr(raw, "completion_tokens_details", None)
    return Usage(
        input_tokens=_int_or_none(getattr(raw, "prompt_tokens", None)),
        cache_hit_tokens=hit,
        output_tokens=_int_or_none(getattr(raw, "completion_tokens", None)),
        reasoning_tokens=_int_or_none(getattr(completion_details, "reasoning_tokens", None)),
    )


@dataclass
class _PartialCall:
    id: str = ""
    name: str = ""
    args: list[str] = field(default_factory=list)
    announced: bool = False


class StreamAssembler:
    """喂入 ``ChatCompletionChunk``，产出中性事件；流结束后 ``finish()`` 得到完整消息。"""

    def __init__(self) -> None:
        self._text: list[str] = []
        self._reasoning: list[str] = []
        self._calls: dict[int, _PartialCall] = {}
        self._index_by_id: dict[str, int] = {}
        self.finish_reason: str | None = None
        self.raw_usage: object | None = None

    def _slot(self, tc: object) -> int:
        index = getattr(tc, "index", None)
        if isinstance(index, int) and not isinstance(index, bool):
            return index
        call_id = getattr(tc, "id", None)
        if call_id:
            if call_id not in self._index_by_id:
                self._index_by_id[call_id] = len(self._calls)
            return self._index_by_id[call_id]
        # 没有 index 也没有 id：续接最近的一个调用（参数片段），一个都没有时新开一个
        return max(self._calls) if self._calls else 0

    def feed(self, chunk: object) -> list[ChatEvent]:
        """处理一个 chunk，返回这一片产生的事件。"""
        events: list[ChatEvent] = []
        usage = getattr(chunk, "usage", None)
        if usage is not None:
            self.raw_usage = usage
        for choice in getattr(chunk, "choices", None) or []:
            delta = getattr(choice, "delta", None)
            if delta is not None:
                reasoning = extra_field(delta, "reasoning_content")
                if isinstance(reasoning, str) and reasoning:
                    self._reasoning.append(reasoning)
                    events.append(ReasoningDelta(reasoning))
                content = getattr(delta, "content", None)
                if isinstance(content, str) and content:
                    self._text.append(content)
                    events.append(TextDelta(content))
                for tc in getattr(delta, "tool_calls", None) or []:
                    slot = self._slot(tc)
                    part = self._calls.setdefault(slot, _PartialCall())
                    tc_id = getattr(tc, "id", None)
                    if tc_id:
                        part.id = tc_id
                        self._index_by_id.setdefault(tc_id, slot)
                    function = getattr(tc, "function", None)
                    name = getattr(function, "name", None)
                    if name:
                        part.name += name
                    arguments = getattr(function, "arguments", None)
                    if arguments:
                        part.args.append(arguments)
                    if part.id and part.name and not part.announced:
                        part.announced = True
                        events.append(ToolCallStarted(slot, part.id, part.name))
            finish_reason = getattr(choice, "finish_reason", None)
            if finish_reason:
                self.finish_reason = finish_reason
        return events

    def finish(self) -> tuple[AssistantMessage, list[ToolCallReady]]:
        """拼出完整的助手消息；工具调用按 index 排序，参数为空时补 ``{}``。"""
        calls = tuple(
            ToolCall(id=p.id or f"call_{i}", name=p.name, arguments="".join(p.args) or "{}")
            for i, p in sorted(self._calls.items())
        )
        message = AssistantMessage(
            content="".join(self._text) or None,
            reasoning_content="".join(self._reasoning) or None,
            tool_calls=calls,
        )
        return message, [ToolCallReady(c) for c in calls]


def message_from_completion(choice_message: object) -> AssistantMessage:
    """非流式响应的 ``choices[0].message`` → 中性助手消息。"""
    calls: list[ToolCall] = []
    for tc in getattr(choice_message, "tool_calls", None) or []:
        function = getattr(tc, "function", None)
        if function is None:
            continue
        calls.append(
            ToolCall(
                id=str(getattr(tc, "id", "") or f"call_{len(calls)}"),
                name=str(getattr(function, "name", "") or ""),
                arguments=str(getattr(function, "arguments", "") or "") or "{}",
            )
        )
    content = getattr(choice_message, "content", None)
    reasoning = extra_field(choice_message, "reasoning_content")
    return AssistantMessage(
        content=content if isinstance(content, str) and content else None,
        reasoning_content=reasoning if isinstance(reasoning, str) and reasoning else None,
        tool_calls=tuple(calls),
    )
