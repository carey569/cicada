"""用例 ``RunTurn``：驱动 ``AgentLoop`` 跑完一轮并收尾（详细设计 §7.3）。

| 结果 | turns | 最后一条事件 |
|---|---|---|
| 正常结束（final / max_steps / length / empty） | completed，写用量、引用、提醒快照 | ``done`` |
| ``ModelUnavailableError`` | failed，model_error，``MODEL_UNAVAILABLE`` | ``error`` |
| ``ContextTooLongError`` | failed，model_error，``CONTEXT_TOO_LONG``；历史起点前移到最近 5 轮 | ``error`` |
| 单轮超用量、超过单轮总时长、模型拒绝请求、其它异常 | failed，internal_error，``INTERNAL`` | ``error`` |
| 用户停止 | cancelled，``TURN_CANCELLED`` | ``error`` |
| 进程退出 | failed，interrupted，``INTERNAL`` | ``error`` |

收尾以数据库为准：如果轮次已经被「停止」接口改成 cancelled，就按 cancelled 收尾。
"""

import asyncio
import logging
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass, field

from ..domain.errors import ContextTooLongError, ModelUnavailableError, TurnBudgetExceededError
from ..domain.model import StopReason, Turn, TurnStatus
from .kernel.approvals import ApprovalGate
from .kernel.citations import RecordResolver
from .kernel.components import AgentComponents
from .kernel.context import TurnContext
from .kernel.events import AgentEvent, TextChunk, TurnDone, TurnFailed
from .kernel.hooks import TurnOutcome
from .kernel.loop import AgentLoop
from .ports import Clock, RecordSearch, UnitOfWorkFactory
from .session_log import SessionLog
from .start_turn import INTERRUPTED_MESSAGE, StartedTurn

logger = logging.getLogger(__name__)

LENGTH_NOTE = "（回答过长被截断，可以让我接着说）"
EMPTY_NOTE = "（这次没有生成回答，请重试）"
CANCELLED_CODE = "TURN_CANCELLED"
CANCELLED_MESSAGE = "已停止生成"

type EventSink = Callable[[AgentEvent], None]


@dataclass
class TurnControl:
    """``TurnSupervisor`` 和 ``RunTurn`` 之间的控制标记。

    Attributes:
        cancel_requested: 用户点了「停止」（区分进程退出时的取消）。
        finishing: 已经进入收尾，不能再取消任务（收尾以数据库状态为准）。
        approvals: 本轮等待用户确认的工具调用（确认接口经 ``TurnSupervisor`` 找到它）。
    """

    cancel_requested: bool = False
    finishing: bool = False
    approvals: ApprovalGate = field(default_factory=ApprovalGate)


def _failed(reason: StopReason, code: str, message: str, turn: Turn) -> TurnOutcome:
    return TurnOutcome(
        status=TurnStatus.FAILED,
        stop_reason=reason,
        usage=turn.usage,
        error_code=code,
        error_message=message,
    )


KEEP_TURNS_AFTER_OVERFLOW = 5
"""模型报告上下文超长后，历史只保留最近这么多轮。"""


class RunTurn:
    """跑完一轮并收尾；事件通过 ``emit`` 交给订阅者。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        loop: AgentLoop,
        components: AgentComponents,
        clock: Clock,
        *,
        record_search: RecordSearch | None,
        turn_timeout_s: float = 600.0,
    ) -> None:
        self._uow = uow
        self._loop = loop
        self._components = components
        self._clock = clock
        self._record_search = record_search
        self._timeout = turn_timeout_s
        self._log = SessionLog(uow)

    async def __call__(
        self, started: StartedTurn, emit: EventSink, control: TurnControl | None = None
    ) -> TurnOutcome:
        """运行一轮。进程退出导致的取消会在收尾后继续抛出 ``CancelledError``。"""
        control = control or TurnControl()
        ctx = TurnContext(
            conversation=started.conversation,
            turn=started.turn,
            history=[],
            messages=[started.user_message],
            user_text=started.user_text,
            timezone=started.timezone,
            started_at=started.turn.started_at,
            resolver=RecordResolver(self._record_search),
            truncated_from=started.truncated_from,
            truncated=started.truncated,
            approvals=control.approvals,
        )
        try:
            async with asyncio.timeout(self._timeout):
                ctx.history = await self._log.context(
                    started.conversation.id or started.turn.conversation_id,
                    started.conversation.context_start_turn_id,
                    started.turn_id,
                )
                async with aclosing(self._loop.run(ctx)) as events:
                    async for event in events:
                        emit(event)
            outcome = TurnOutcome(
                status=TurnStatus.COMPLETED,
                stop_reason=ctx.stop_reason or StopReason.FINAL,
                usage=ctx.turn.usage,
                message_id=ctx.last_assistant_id,
            )
        except asyncio.CancelledError:
            control.finishing = True
            if not control.cancel_requested:
                outcome = _failed(StopReason.INTERRUPTED, "INTERNAL", INTERRUPTED_MESSAGE, ctx.turn)
                await self._finish(ctx, outcome, emit)
                raise
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            outcome = TurnOutcome(
                status=TurnStatus.CANCELLED,
                stop_reason=StopReason.CANCELLED,
                usage=ctx.turn.usage,
                error_code=CANCELLED_CODE,
                error_message=CANCELLED_MESSAGE,
            )
        except ContextTooLongError as err:
            logger.warning("轮次 %s 输入超过模型上下文长度，缩短历史", started.turn_id)
            await self._shrink_context(ctx)
            outcome = _failed(StopReason.MODEL_ERROR, "CONTEXT_TOO_LONG", str(err), ctx.turn)
        except ModelUnavailableError as err:
            outcome = _failed(StopReason.MODEL_ERROR, "MODEL_UNAVAILABLE", str(err), ctx.turn)
        except TurnBudgetExceededError as err:
            logger.warning("轮次 %s 超过单轮用量上限：%s", started.turn_id, err)
            outcome = _failed(
                StopReason.INTERNAL_ERROR, "INTERNAL", "本轮用量超过上限，请换个问法重试", ctx.turn
            )
        except TimeoutError:
            logger.warning("轮次 %s 超过单轮总时长 %s 秒", started.turn_id, self._timeout)
            outcome = _failed(StopReason.INTERNAL_ERROR, "INTERNAL", "回答超时，请重试", ctx.turn)
        except Exception:
            logger.exception("轮次 %s 出错", started.turn_id)
            outcome = _failed(StopReason.INTERNAL_ERROR, "INTERNAL", "服务器内部错误", ctx.turn)
        control.finishing = True
        return await self._finish(ctx, outcome, emit)

    async def _shrink_context(self, ctx: TurnContext) -> None:
        """上下文超长：把历史起点前移，只保留最近 ``KEEP_TURNS_AFTER_OVERFLOW`` 轮（详细设计 §10）。

        已经不足这么多轮时每次再少保留一轮，最后不带任何历史，保证重试总能缩短输入。
        """
        try:
            async with self._uow() as uow:
                conversation = await uow.conversations.get(
                    ctx.turn.conversation_id, for_update=True
                )
                sizes = await uow.turns.completed_sizes(
                    ctx.turn.conversation_id, conversation.context_start_turn_id, ctx.turn_id
                )
                keep = (
                    KEEP_TURNS_AFTER_OVERFLOW
                    if len(sizes) > KEEP_TURNS_AFTER_OVERFLOW
                    else max(len(sizes) - 1, 0)
                )
                start = sizes[-keep].turn_id if keep else ctx.turn_id
                if start != conversation.context_start_turn_id:
                    conversation.move_context_start(start, self._clock.now())
                    await uow.conversations.save(conversation)
                    await uow.commit()
        except Exception:
            logger.exception("轮次 %s 缩短历史失败", ctx.turn_id)

    async def _finish(self, ctx: TurnContext, outcome: TurnOutcome, emit: EventSink) -> TurnOutcome:
        """写轮次状态（以数据库为准）→ ``turn_end`` 钩子 → 最后一条事件。"""
        try:
            outcome = await self._save(ctx, outcome)
        except Exception:
            logger.exception("轮次 %s 收尾写库失败", ctx.turn_id)
            if outcome.status is TurnStatus.COMPLETED:
                outcome = _failed(StopReason.INTERNAL_ERROR, "INTERNAL", "服务器内部错误", ctx.turn)
        await self._components.hook_chain().turn_end(ctx, outcome)
        if outcome.status is TurnStatus.COMPLETED:
            if outcome.stop_reason is StopReason.LENGTH:
                emit(TextChunk(LENGTH_NOTE))
            elif outcome.stop_reason is StopReason.EMPTY:
                emit(TextChunk(EMPTY_NOTE))
            emit(TurnDone(message_id=ctx.last_assistant_id, usage=ctx.turn.usage))
        else:
            emit(
                TurnFailed(
                    code=outcome.error_code or "INTERNAL",
                    message=outcome.error_message or "服务器内部错误",
                )
            )
        return outcome

    async def _save(self, ctx: TurnContext, outcome: TurnOutcome) -> TurnOutcome:
        now = self._clock.now()
        async with self._uow() as uow:
            turn = await uow.turns.get(ctx.turn_id, for_update=True)
            turn.steps = max(turn.steps, ctx.turn.steps)
            turn.usage = ctx.turn.usage
            turn.last_input_tokens = ctx.turn.last_input_tokens
            if turn.is_running:
                if outcome.status is TurnStatus.COMPLETED:
                    turn.complete(
                        outcome.stop_reason or StopReason.FINAL,
                        now,
                        citations=tuple(ctx.citations),
                        reminder_refs=tuple(ctx.reminders),
                    )
                elif outcome.status is TurnStatus.CANCELLED:
                    turn.cancel(now)
                else:
                    turn.fail(
                        outcome.stop_reason or StopReason.INTERNAL_ERROR,
                        outcome.error_code or "INTERNAL",
                        outcome.error_message or "服务器内部错误",
                        now,
                    )
            else:
                # 已经被「停止」接口或过期回收改掉了状态：保留它，只补上用量和快照
                turn.citations = tuple(ctx.citations)
                turn.reminder_refs = tuple(ctx.reminders)
                outcome = TurnOutcome(
                    status=turn.status,
                    stop_reason=turn.stop_reason,
                    usage=ctx.turn.usage,
                    message_id=ctx.last_assistant_id,
                    error_code=turn.error_code,
                    error_message=turn.error_message,
                )
            await uow.turns.save(turn)
            await uow.commit()
        ctx.turn.status = turn.status
        ctx.turn.stop_reason = turn.stop_reason
        return outcome
