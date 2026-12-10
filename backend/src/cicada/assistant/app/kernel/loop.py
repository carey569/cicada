"""``AgentLoop``：一轮对话的循环（详细设计 §4.2）。

- 循环是 async generator，只产出 ``AgentEvent``，不知道 SSE 的存在。
- 每一步：发请求（流式）→ 流结束后把助手消息写进日志 → 执行工具 → 按 ``tool_calls`` 的顺序写工具结果。
  只在 ``Finished`` 之后写日志：流中途断掉的那一步不入日志，本轮按失败处理。
- 一轮最多 ``max_steps`` 次允许调用工具的请求；第 ``max_steps`` 步最后一条工具结果追加 ``notice``，
  再发一次 ``tool_choice="none"`` 的收尾请求。
- 同一步里的只读工具并发执行；写工具按原顺序逐个执行。
- 循环本身不捕获模型和内部异常，由 ``RunTurn`` 统一收尾。
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import replace

from ...domain.model import LogMessage, Role, StopReason, ToolCall
from ..ports import ChatModel, Finished, ModelOutput, ReasoningDelta, TextDelta, ToolChoice
from ..session_log import SessionLog, build_request, visible_messages
from .approvals import ApprovalOutcome, ApprovalRequest
from .citations import CitationTracker
from .components import AgentComponents
from .context import LoopSettings, TurnContext
from .events import (
    AgentEvent,
    ApprovalRequested,
    ApprovalResolved,
    CitationFound,
    ReminderChanged,
    TextChunk,
    Thinking,
    ToolFinished,
    ToolStarted,
)
from .hooks import HookChain, PreparedCall, ToolDecision
from .tools import (
    ToolArgumentError,
    ToolCodec,
    ToolDomainError,
    ToolPermission,
    ToolResult,
)

logger = logging.getLogger(__name__)

LIMIT_NOTICE = "已达到本轮工具调用上限，接下来请基于已有信息直接回答用户"
FAILURE_HINT = "这个工具已经连续失败，不要再重试，直接告诉用户情况"
TOOL_FAILED_MESSAGE = "工具执行失败，请告诉用户稍后再试"
SKIPPED_MESSAGE = "回答被截断，这个工具调用没有执行"
DENIED_MESSAGE = "此操作需要用户批准，当前版本不支持"
DEFAULT_QUESTION = "要执行这个操作吗？"
_PROTECTED_KEYS = frozenset({"error", "notice", "hint", "truncated"})


class ModelStreamIncompleteError(RuntimeError):
    """模型的流没有给出结束事件（适配器的缺陷）。"""


def dumps_payload(payload: object) -> str:
    """工具结果的 JSON 字符串（紧凑、保留中文）。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def fit_payload(payload: dict[str, object], max_chars: int) -> dict[str, object]:
    """结果超过 ``max_chars`` 字时截断并加 ``"truncated": true``：先去掉最长列表的末尾项，再把最长的
    字符串砍半，直到放得下（``error``、``notice``、``hint`` 不动）。"""
    if len(dumps_payload(payload)) <= max_chars:
        return payload
    data: dict[str, object] = json.loads(dumps_payload(payload))
    data["truncated"] = True
    for _ in range(500):
        if len(dumps_payload(data)) <= max_chars:
            break
        longest_list = _longest_list(data)
        if longest_list is not None:
            longest_list.pop()
            continue
        found = _longest_string(data)
        if found is None:
            break
        holder, key, value = found
        if len(value) <= 20:
            break
        holder[key] = value[: len(value) // 2] + "…"  # type: ignore[index]  # holder 是 dict 或 list
    return data


def _longest_list(value: object) -> list[object] | None:
    best: list[object] | None = None
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(v for k, v in item.items() if k not in _PROTECTED_KEYS)
        elif isinstance(item, list):
            if len(item) > 1 and (best is None or len(item) > len(best)):
                best = item
            stack.extend(item)
    return best


def _longest_string(value: object) -> tuple[object, object, str] | None:
    best: tuple[object, object, str] | None = None
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        entries: list[tuple[object, object]] = []
        if isinstance(item, dict):
            entries = [(k, v) for k, v in item.items() if k not in _PROTECTED_KEYS]
        elif isinstance(item, list):
            entries = list(enumerate(item))
        for key, child in entries:
            if isinstance(child, str):
                if best is None or len(child) > len(best[2]):
                    best = (item, key, child)
            else:
                stack.append(child)
    return best


def _approval_request(decision: ToolDecision | None, call: PreparedCall) -> ApprovalRequest:
    """钩子没给确认内容时，用工具的进度说明凑一个。"""
    if decision is not None and decision.request is not None:
        return decision.request
    return ApprovalRequest(question=DEFAULT_QUESTION, content=call.label)


def stop_reason_for(output: ModelOutput, closing: bool) -> StopReason:
    """一轮在这一步结束时的原因。"""
    if output.finish_reason == "length":
        return StopReason.LENGTH
    if closing:
        return StopReason.MAX_STEPS
    if not output.text.strip():
        return StopReason.EMPTY
    return StopReason.FINAL


class AgentLoop:
    """一轮对话的循环。"""

    def __init__(
        self,
        model: ChatModel,
        log: SessionLog,
        parts: AgentComponents,
        codec: ToolCodec,
        settings: LoopSettings,
    ) -> None:
        self._model = model
        self._log = log
        self._parts = parts
        self._codec = codec
        self._settings = settings

    @property
    def settings(self) -> LoopSettings:
        """循环参数。"""
        return self._settings

    async def run(self, turn: TurnContext) -> AsyncGenerator[AgentEvent]:
        """运行一轮，产出事件；结束时 ``turn.stop_reason`` 已设置。"""
        hooks = self._parts.hook_chain()
        citations = CitationTracker(turn.resolver)
        max_steps = self._settings.max_steps
        definitions = self._parts.tools.definitions

        for _ in range(max_steps + 1):
            step = turn.turn.advance()
            closing = step > max_steps
            await hooks.before_step(turn, step)
            choice: ToolChoice = "none" if closing else "auto"
            request = build_request(
                binding=turn.conversation.binding,
                turn=turn.turn,
                messages=visible_messages(turn.history, turn.messages, step),
                tools=definitions,
                tool_choice=choice,
                max_output_tokens=self._settings.max_output_tokens,
                step=step,
            )
            await hooks.before_request(turn, request)

            output: ModelOutput | None = None
            announced = False
            async with aclosing(self._model.stream(request)) as events:
                async for event in events:
                    match event:
                        case ReasoningDelta():
                            if not announced:
                                announced = True
                                yield Thinking()
                        case TextDelta(text=delta):
                            if delta:
                                yield TextChunk(delta)
                                for ref in await citations.feed(delta):
                                    yield CitationFound(ref)
                        case Finished(output=finished):
                            output = finished
            if output is None:
                raise ModelStreamIncompleteError("模型的流没有结束事件")
            for ref in await citations.flush():
                yield CitationFound(ref)
            turn.citations = list(citations.found)
            turn.invalid_citations = citations.invalid

            assistant = await self._log.append(
                LogMessage(
                    conversation_id=turn.conversation_id,
                    turn_id=turn.turn_id,
                    step=step,
                    role=Role.ASSISTANT,
                    text=output.text,
                    reasoning_content=output.reasoning,
                    tool_calls=output.tool_calls,
                    usage=output.usage,
                    meta={"toolChoice": choice, "finishReason": output.finish_reason},
                )
            )
            turn.messages.append(assistant)
            turn.last_assistant_id = assistant.id
            turn.turn.record_step(output.usage)
            turn.answer_parts.append(output.text)

            if closing or not output.tool_calls or output.finish_reason == "length":
                if output.tool_calls:
                    await self._skip_tools(turn, step, output.tool_calls)
                turn.stop_reason = stop_reason_for(output, closing)
                return
            async for tool_event in self._run_tools(
                turn, step, output.tool_calls, hooks, near_limit=step == max_steps
            ):
                yield tool_event

    # ---- 工具 ----

    def _prepare(self, call: ToolCall) -> PreparedCall:
        spec = self._parts.tools.get(call.name)
        if spec is None:
            return PreparedCall(
                call_id=call.id,
                name=call.name,
                arguments=call.arguments,
                spec=None,
                args=None,
                error=ToolResult.error("UNKNOWN_TOOL", f"没有名为 {call.name} 的工具"),
                label=f"调用未知工具 {call.name}",
            )
        try:
            args = self._codec.parse(spec, call.arguments)
        except ToolArgumentError as err:
            return PreparedCall(
                call_id=call.id,
                name=call.name,
                arguments=call.arguments,
                spec=spec,
                args=None,
                error=ToolResult.error("INVALID_ARGUMENT", str(err)),
                label=spec.label(None),
            )
        return PreparedCall(
            call_id=call.id,
            name=call.name,
            arguments=call.arguments,
            spec=spec,
            args=args,
            error=None,
            label=spec.label(args),
        )

    async def _run_tools(
        self,
        turn: TurnContext,
        step: int,
        calls: Sequence[ToolCall],
        hooks: HookChain,
        *,
        near_limit: bool,
    ) -> AsyncGenerator[AgentEvent]:
        """先问钩子（同一步的调用一起问），需要确认的请用户确认，然后执行：只读并发、写入按顺序。"""
        prepared = [self._prepare(c) for c in calls]
        for p in prepared:
            yield ToolStarted(p.call_id, p.name, p.label)

        decisions = list(await asyncio.gather(*(self._decide(turn, p, hooks) for p in prepared)))
        approvals: dict[int, ApprovalOutcome] = {}
        asks = [i for i, d in enumerate(decisions) if d is not None and d.action == "ask"]
        if asks and turn.approvals is not None:
            gate = turn.approvals
            timeout = self._settings.approval_timeout_s
            requests = {i: _approval_request(decisions[i], prepared[i]) for i in asks}
            for i in asks:
                gate.open(prepared[i].call_id, prepared[i].name, requests[i], timeout)
            for i in asks:
                yield ApprovalRequested(prepared[i].call_id, prepared[i].name, requests[i], timeout)
            answers = await asyncio.gather(*(gate.wait(prepared[i].call_id) for i in asks))
            for i, answer in zip(asks, answers, strict=True):
                approvals[i] = answer
                yield ApprovalResolved(prepared[i].call_id, answer)

        results: dict[int, ToolResult] = {}
        reads = [
            i
            for i, p in enumerate(prepared)
            if p.ok and p.spec is not None and p.spec.permission is ToolPermission.READ
        ]
        outcomes = await asyncio.gather(
            *(
                self._execute(turn, prepared[i], decisions[i], approvals.get(i), hooks)
                for i in reads
            )
        )
        results.update(zip(reads, outcomes, strict=True))
        for i, p in enumerate(prepared):
            if i not in results:
                results[i] = await self._execute(turn, p, decisions[i], approvals.get(i), hooks)

        last = len(prepared) - 1
        for i, p in enumerate(prepared):
            result = results[i]
            payload = dict(result.payload)
            if not result.ok:
                turn.tool_failures[p.name] += 1
                if turn.tool_failures[p.name] >= self._settings.failure_hint_after:
                    payload["hint"] = FAILURE_HINT
            if near_limit and i == last:
                payload["notice"] = LIMIT_NOTICE
            payload = fit_payload(payload, self._settings.tool_result_max_chars)
            meta: dict[str, object] = {
                "tool": p.name,
                "ok": result.ok,
                "errorCode": result.error_code,
                "durationMs": result.duration_ms,
                "label": p.label,
            }
            if i in approvals:
                meta["approval"] = approvals[i].value
            message = await self._log.append(
                LogMessage(
                    conversation_id=turn.conversation_id,
                    turn_id=turn.turn_id,
                    step=step,
                    role=Role.TOOL,
                    text=dumps_payload(payload),
                    tool_call_id=p.call_id,
                    meta=meta,
                )
            )
            turn.messages.append(message)
            turn.tools_called[p.name] += 1
            yield ToolFinished(p.call_id, p.name, result.ok)
            for change in result.reminder_changes:
                turn.remember_reminder(change)
                yield ReminderChanged(change)
            turn.resolver.remember(result.records)

    async def _decide(
        self, turn: TurnContext, call: PreparedCall, hooks: HookChain
    ) -> ToolDecision | None:
        """问 ``before_tool`` 钩子；参数有错、未知工具不用问（返回 None）。"""
        if not call.ok:
            return None
        return await hooks.before_tool(turn, call)

    async def _execute(
        self,
        turn: TurnContext,
        call: PreparedCall,
        decision: ToolDecision | None,
        approval: ApprovalOutcome | None,
        hooks: HookChain,
    ) -> ToolResult:
        """参数错误直接返回 → 钩子拒绝或用户没同意时返回错误 → 带超时执行 → ``after_tool``。"""
        started = time.monotonic()
        result: ToolResult
        if call.error is not None or call.spec is None or decision is None:
            result = call.error or ToolResult.error("UNKNOWN_TOOL", f"没有名为 {call.name} 的工具")
        elif decision.action == "deny":
            result = ToolResult.error("PERMISSION_DENIED", decision.reason or DENIED_MESSAGE)
        elif decision.action == "ask" and approval is not ApprovalOutcome.ALLOWED:
            result = self._not_approved(approval, decision.reason)
        else:
            result = await self._invoke(turn, call)
        result = replace(result, duration_ms=int((time.monotonic() - started) * 1000))
        return await hooks.after_tool(turn, call, result)

    def _not_approved(self, approval: ApprovalOutcome | None, hint: str) -> ToolResult:
        """用户不允许、超时，或者这一轮没有确认通道。``hint`` 是钩子给模型的下一步建议。"""
        if approval is ApprovalOutcome.DENIED:
            return ToolResult.error("USER_DENIED", f"用户没有同意这次操作。{hint}".strip())
        if approval is ApprovalOutcome.EXPIRED:
            minutes = max(1, round(self._settings.approval_timeout_s / 60))
            return ToolResult.error(
                "APPROVAL_EXPIRED", f"用户 {minutes} 分钟内没有确认，这次没有执行。{hint}".strip()
            )
        return ToolResult.error("PERMISSION_DENIED", DENIED_MESSAGE)

    async def _invoke(self, turn: TurnContext, call: PreparedCall) -> ToolResult:
        assert call.spec is not None  # noqa: S101  调用方已检查
        try:
            async with asyncio.timeout(self._settings.tool_timeout_s):
                return await call.spec.handler(turn, call.args)
        except ToolArgumentError as err:
            return ToolResult.error("INVALID_ARGUMENT", str(err))
        except ToolDomainError as err:
            return ToolResult.error(err.code, err.message)
        except TimeoutError:
            logger.warning("工具 %s 超时（%s 秒）", call.name, self._settings.tool_timeout_s)
            return ToolResult.error("TOOL_FAILED", TOOL_FAILED_MESSAGE)
        except Exception:
            logger.exception("工具 %s 执行失败", call.name)
            return ToolResult.error("TOOL_FAILED", TOOL_FAILED_MESSAGE)

    async def _skip_tools(self, turn: TurnContext, step: int, calls: Sequence[ToolCall]) -> None:
        """回答被截断或收尾请求仍带了工具调用：不执行，但补上工具结果，保证日志能原样发给模型。"""
        for call in calls:
            message = await self._log.append(
                LogMessage(
                    conversation_id=turn.conversation_id,
                    turn_id=turn.turn_id,
                    step=step,
                    role=Role.TOOL,
                    text=dumps_payload({"error": "TOOL_SKIPPED", "message": SKIPPED_MESSAGE}),
                    tool_call_id=call.id,
                    meta={
                        "tool": call.name,
                        "ok": False,
                        "errorCode": "TOOL_SKIPPED",
                        "durationMs": 0,
                        "label": "",
                        "skipped": True,
                    },
                )
            )
            turn.messages.append(message)
