"""``AgentEvent`` → SSE（共用约定第 6 节）。

| AgentEvent | SSE 事件 | data |
|---|---|---|
| （开始推流） | ``turn`` | ``{conversationId, turnId}`` |
| ``Thinking`` | ``thinking`` | ``{}`` |
| ``TextChunk`` | ``text`` | ``{delta}`` |
| ``ToolStarted`` | ``tool_start`` | ``{callId, name, label}`` |
| ``ToolFinished`` | ``tool_end`` | ``{callId, name, ok}`` |
| ``ApprovalRequested`` | ``approval`` | ``{callId, name, question, content, items: [{text, kind}], note, timeoutSeconds}`` |
| ``ApprovalResolved`` | ``approval_end`` | ``{callId, outcome}``（``allowed`` / ``denied`` / ``expired``） |
| ``CitationFound`` | ``citation`` | ``{recordId, kind, title, snippet, createdAt}`` |
| ``ReminderChanged`` | ``reminder`` | ``{reminderId, title, nextFireAt, rrule}`` |
| ``TurnDone`` | ``done`` | ``{messageId, usage: {inputTokens, cacheHitTokens, outputTokens}}`` |
| ``TurnFailed`` | ``error`` | ``{code, message, requestId}`` |

``done`` 和 ``error`` 互斥，都是最后一条；之后关闭流。连接空闲时每 ``ping_interval`` 秒发一行注释
``: ping``。客户端断开只是这个订阅者离开：本轮在后台继续跑完并写入日志。
"""

import asyncio
from collections.abc import AsyncGenerator

from cicada.assistant.app.kernel.approvals import PendingApproval
from cicada.assistant.app.kernel.events import (
    TERMINAL_EVENTS,
    AgentEvent,
    ApprovalRequested,
    ApprovalResolved,
    CitationFound,
    ReminderChanged,
    TextChunk,
    Thinking,
    ToolFinished,
    ToolStarted,
    TurnDone,
    TurnFailed,
    TurnStarted,
)
from cicada.assistant.app.start_turn import StartedTurn
from cicada.assistant.app.supervisor import Subscription
from cicada.platform.api import encode_sse, encode_sse_comment, sse_error

from .schemas import (
    ApprovalEndEventOut,
    DoneEventOut,
    TextEventOut,
    ThinkingEventOut,
    ToolEndEventOut,
    ToolStartEventOut,
    TurnEventOut,
    approval_out,
    citation_out,
    reminder_out,
    usage_out,
)


def encode_event(event: AgentEvent) -> bytes:
    """编码一条事件。"""
    match event:
        case TurnStarted():
            return encode_sse(
                "turn",
                TurnEventOut(
                    conversation_id=str(event.conversation_id), turn_id=str(event.turn_id)
                ),
            )
        case Thinking():
            return encode_sse("thinking", ThinkingEventOut())
        case TextChunk():
            return encode_sse("text", TextEventOut(delta=event.delta))
        case ToolStarted():
            return encode_sse(
                "tool_start",
                ToolStartEventOut(call_id=event.call_id, name=event.name, label=event.label),
            )
        case ToolFinished():
            return encode_sse(
                "tool_end", ToolEndEventOut(call_id=event.call_id, name=event.name, ok=event.ok)
            )
        case ApprovalRequested():
            pending = PendingApproval(event.call_id, event.name, event.request, event.timeout_s)
            return encode_sse("approval", approval_out(pending))
        case ApprovalResolved():
            return encode_sse(
                "approval_end",
                ApprovalEndEventOut(call_id=event.call_id, outcome=event.outcome.value),
            )
        case CitationFound():
            return encode_sse("citation", citation_out(event.ref))
        case ReminderChanged():
            return encode_sse("reminder", reminder_out(event.ref))
        case TurnDone():
            return encode_sse(
                "done",
                DoneEventOut(
                    message_id=None if event.message_id is None else str(event.message_id),
                    usage=usage_out(event.usage),
                ),
            )
        case TurnFailed():
            return sse_error(event.code, event.message)


async def stream_turn(
    started: StartedTurn, subscription: Subscription, *, ping_interval: float = 15.0
) -> AsyncGenerator[bytes]:
    """一轮的事件流：先发 ``turn``，再转发后台任务的事件，直到 ``done`` / ``error``。"""
    try:
        yield encode_event(TurnStarted(started.turn.conversation_id, started.turn_id))
        while True:
            try:
                event = await asyncio.wait_for(subscription.get(), timeout=ping_interval)
            except TimeoutError:
                yield encode_sse_comment("ping")
                continue
            yield encode_event(event)
            if isinstance(event, TERMINAL_EVENTS):
                return
    finally:
        subscription.close()
