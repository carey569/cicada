"""``ChatModel`` / ``ModelCatalog`` 的实现：基于 ``platform/llm`` 的 ``agent`` 角色（详细设计 §4.1）。

- 会话日志（中性格式）→ 模型层的消息：user → ``UserMessage``；assistant → ``AssistantMessage``（正文、
  ``reasoning_content`` 原样回传、工具调用）；tool → ``ToolMessage``。只调用工具时正文传 None，
  由模型层按协议发空字符串。
- 模型层的异常转换成本领域异常：``BadRequestError``（400，通常是我们的缺陷，例如 ``reasoning_content``
  回传不对）→ ``ModelRequestError``（本轮按内部错误失败）；其它 ``LLMError`` → ``ModelUnavailableError``。
- 会话创建时绑定 provider、模型和思考开关；``ModelRouter`` 只能用当前配置的 ``agent`` 模型，所以配置换了
  模型（或思考开关）、或模型已下线时，旧会话视为不可用（前端引导新建会话）。
"""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from cicada.assistant.app.ports import (
    Finished,
    FinishReason,
    ModelEvent,
    ModelOutput,
    ModelRequest,
    ReasoningDelta,
    TextDelta,
)
from cicada.assistant.domain.errors import (
    ContextTooLongError,
    ModelRequestError,
    ModelUnavailableError,
)
from cicada.assistant.domain.model import LogMessage, ModelBinding, Role, ToolCall, Usage
from cicada.platform.llm import (
    AssistantMessage,
    BadRequestError,
    CallContext,
    ChatRequest,
    ChatResult,
    Completed,
    LLMError,
    Message,
    ModelRouter,
    SystemMessage,
    ToolMessage,
    UserMessage,
)
from cicada.platform.llm import (
    ContextTooLongError as LlmContextTooLongError,
)
from cicada.platform.llm import ReasoningDelta as LlmReasoningDelta
from cicada.platform.llm import TextDelta as LlmTextDelta
from cicada.platform.llm import ToolCall as LlmToolCall
from cicada.platform.llm import ToolSpec as LlmToolSpec
from cicada.platform.llm import Usage as LlmUsage

PURPOSE = "assistant.step"
UNAVAILABLE_STATUSES = frozenset({"model_missing"})


def to_llm_message(message: LogMessage) -> Message:
    """一条日志 → 模型层的消息。"""
    if message.role is Role.USER:
        return UserMessage(content=message.text)
    if message.role is Role.ASSISTANT:
        return AssistantMessage(
            content=message.text or None,
            reasoning_content=message.reasoning_content,
            tool_calls=tuple(
                LlmToolCall(id=c.id, name=c.name, arguments=c.arguments) for c in message.tool_calls
            ),
        )
    return ToolMessage(tool_call_id=message.tool_call_id or "", content=message.text)


def to_chat_request(request: ModelRequest) -> ChatRequest:
    """中性请求 → 模型层的 ``ChatRequest``。"""
    return ChatRequest(
        messages=(
            SystemMessage(content=request.system),
            *(to_llm_message(m) for m in request.messages),
        ),
        tools=tuple(
            LlmToolSpec(name=t.name, description=t.description, parameters=dict(t.parameters))
            for t in request.tools
        ),
        tool_choice=request.tool_choice,
        max_output_tokens=request.max_output_tokens,
    )


def to_usage(usage: LlmUsage) -> Usage:
    """缺失的数按 0 计。"""
    return Usage(
        input_tokens=usage.input_tokens or 0,
        cache_hit_tokens=usage.cache_hit_tokens or 0,
        output_tokens=usage.output_tokens or 0,
        reasoning_tokens=usage.reasoning_tokens or 0,
    )


def to_output(result: ChatResult) -> ModelOutput:
    """模型层的结果 → 中性结果。"""
    message = result.message
    calls = tuple(ToolCall(id=c.id, name=c.name, arguments=c.arguments) for c in message.tool_calls)
    finish_reason: FinishReason
    if result.finish_reason == "length":
        finish_reason = "length"
    elif calls:
        finish_reason = "tool_calls"
    else:
        finish_reason = "stop"
    return ModelOutput(
        text=message.content or "",
        reasoning=message.reasoning_content,
        tool_calls=calls,
        finish_reason=finish_reason,
        usage=to_usage(result.usage),
    )


class RouterChatModel:
    """``ChatModel`` + ``ModelCatalog``：``ModelRouter.chat("agent")``。"""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    def current_binding(self) -> ModelBinding:
        """当前 ``agent`` 角色的 provider、模型和思考参数。"""
        info = self._router.chat("agent").info
        role = self._router.config.roles.agent
        return ModelBinding(
            provider=info.provider,
            model=info.model,
            thinking=role.thinking,
            effort=role.effort if role.thinking else None,
        )

    def is_available(self, binding: ModelBinding) -> bool:
        """绑定的模型就是当前配置的模型（思考开关也一致），且没有被检查为已下线。"""
        current = self.current_binding()
        same = (binding.provider, binding.model, binding.thinking) == (
            current.provider,
            current.model,
            current.thinking,
        )
        return same and self._router.health.get("agent").status not in UNAVAILABLE_STATUSES

    async def stream(self, request: ModelRequest) -> AsyncGenerator[ModelEvent]:
        """流式调用；最后产出 ``Finished``。

        Raises:
            ModelUnavailableError: 模型不可用、重试后仍失败。
            ModelRequestError: 模型拒绝了请求（400）。
        """
        if not self.is_available(request.binding):
            raise ModelUnavailableError("会话绑定的模型已经不可用，请新建对话")
        ctx = CallContext(
            purpose=PURPOSE,
            conversation_id=request.trace.conversation_id,
            turn_id=request.trace.turn_id,
            step=request.trace.step,
        )
        result: ChatResult | None = None
        try:
            async with aclosing(
                self._router.chat("agent").stream(to_chat_request(request), ctx)
            ) as events:
                async for event in events:
                    if isinstance(event, LlmReasoningDelta):
                        yield ReasoningDelta(event.text)
                    elif isinstance(event, LlmTextDelta):
                        yield TextDelta(event.text)
                    elif isinstance(event, Completed):
                        result = event.result
        except LlmContextTooLongError as err:
            raise ContextTooLongError() from err
        except BadRequestError as err:
            raise ModelRequestError(f"模型拒绝了请求：{err.message}") from err
        except LLMError as err:
            raise ModelUnavailableError() from err
        if result is None:
            raise ModelUnavailableError("模型没有返回结果")
        yield Finished(to_output(result))
