"""``EventLogHook``（order 30）：写事件日志（详细设计 §7.4）。

| 事件 | data |
|---|---|
| ``assistant.turn.started`` | ``{conversationId, truncatedFrom?, contextStart?}`` |
| ``assistant.tool.called`` | ``{step, tool, ok, errorCode, durationMs}`` |
| ``assistant.turn.completed`` | ``{conversationId, steps, stopReason, usage, citations, invalidCitations, uncited}`` |
| ``assistant.turn.failed`` | ``{conversationId, steps, errorCode}`` |
| ``assistant.turn.cancelled`` | ``{conversationId, steps}`` |

写事件失败只记日志，不影响本轮。
"""

import logging
from collections.abc import Mapping

from ...domain.model import TurnStatus
from ..kernel.context import TurnContext
from ..kernel.hooks import AgentHook, PreparedCall, TurnOutcome
from ..kernel.tools import ToolResult
from ..ports import SUBJECT_TURN, EventLog

logger = logging.getLogger(__name__)

UNCITED_MIN_CHARS = 50
"""回答超过这么多字、调用过检索却一个引用都没有，记 ``uncited``。"""


class EventLogHook(AgentHook):
    """轮次开始、工具调用、轮次结束各写一条事件。"""

    name = "event_log"
    order = 30

    def __init__(self, events: EventLog) -> None:
        self._events = events

    async def _append(self, type_: str, turn: TurnContext, data: Mapping[str, object]) -> None:
        try:
            await self._events.append(type_, SUBJECT_TURN, str(turn.turn_id), data)
        except Exception:
            logger.warning("写事件 %s 失败", type_, exc_info=True)

    async def before_step(self, turn: TurnContext, step: int) -> None:
        """第一步之前写 ``assistant.turn.started``。"""
        if step != 1:
            return
        data: dict[str, object] = {"conversationId": str(turn.conversation_id)}
        if turn.truncated:
            data["truncatedFrom"] = (
                None if turn.truncated_from is None else str(turn.truncated_from)
            )
            start = turn.conversation.context_start_turn_id
            data["contextStart"] = None if start is None else str(start)
        await self._append("assistant.turn.started", turn, data)

    async def after_tool(
        self, turn: TurnContext, call: PreparedCall, result: ToolResult
    ) -> ToolResult:
        """每次工具调用写 ``assistant.tool.called``。"""
        await self._append(
            "assistant.tool.called",
            turn,
            {
                "step": turn.turn.steps,
                "tool": call.name,
                "ok": result.ok,
                "errorCode": result.error_code,
                "durationMs": result.duration_ms,
            },
        )
        return result

    async def turn_end(self, turn: TurnContext, outcome: TurnOutcome) -> None:
        """写完成 / 失败 / 停止事件。"""
        base: dict[str, object] = {
            "conversationId": str(turn.conversation_id),
            "steps": turn.turn.steps,
        }
        if outcome.status is TurnStatus.COMPLETED:
            usage = outcome.usage
            uncited = (
                turn.tools_called["search_records"] > 0
                and len(turn.answer) > UNCITED_MIN_CHARS
                and not turn.citations
                and turn.invalid_citations == 0
            )
            await self._append(
                "assistant.turn.completed",
                turn,
                {
                    **base,
                    "stopReason": None
                    if outcome.stop_reason is None
                    else outcome.stop_reason.value,
                    "usage": {
                        "inputTokens": usage.input_tokens,
                        "cacheHitTokens": usage.cache_hit_tokens,
                        "outputTokens": usage.output_tokens,
                        "reasoningTokens": usage.reasoning_tokens,
                    },
                    "citations": len(turn.citations),
                    "invalidCitations": turn.invalid_citations,
                    "uncited": uncited,
                },
            )
        elif outcome.status is TurnStatus.CANCELLED:
            await self._append("assistant.turn.cancelled", turn, base)
        else:
            await self._append(
                "assistant.turn.failed", turn, {**base, "errorCode": outcome.error_code}
            )
