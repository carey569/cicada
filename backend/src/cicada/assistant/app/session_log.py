"""会话日志（详细设计 §3）：模型看得到的，日志里一定有。任何一次模型请求都能只用
``turns`` + ``messages`` 两张表原样重建。每次写入是一个短事务，模型请求和工具执行都不在事务里。
"""

from collections.abc import Sequence

from ..domain.model import ConversationId, LogMessage, ModelBinding, Turn, TurnId
from .ports import ModelRequest, ToolChoice, ToolDefinition, Trace, UnitOfWorkFactory


class SessionLog:
    """会话日志的读写（每次调用一个短事务）。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def append(self, message: LogMessage) -> LogMessage:
        """追加一条，返回带 ID 的消息。"""
        async with self._uow() as uow:
            saved = await uow.messages.add(message)
            await uow.commit()
        return saved

    async def context(
        self, conversation_id: ConversationId, start: TurnId | None, before: TurnId
    ) -> list[LogMessage]:
        """截断起点之后、本轮之前，所有已完成轮次的消息（按 ID 排序）。"""
        async with self._uow() as uow:
            return await uow.messages.context(conversation_id, start, before)

    async def turn_messages(self, turn_id: TurnId) -> list[LogMessage]:
        """一轮的全部消息（按 ID 排序）。"""
        async with self._uow() as uow:
            return await uow.messages.for_turns([turn_id])


def visible_messages(
    history: Sequence[LogMessage], turn_messages: Sequence[LogMessage], step: int
) -> list[LogMessage]:
    """第 ``step`` 次请求能看到的消息：历史 + 本轮 step 更小的消息（用户消息是 step 0）。"""
    return [*history, *(m for m in turn_messages if m.step < step)]


def build_request(
    *,
    binding: ModelBinding,
    turn: Turn,
    messages: Sequence[LogMessage],
    tools: Sequence[ToolDefinition],
    tool_choice: ToolChoice,
    max_output_tokens: int,
    step: int,
) -> ModelRequest:
    """组装一次请求（§3.2）：system 是本轮的系统提示，工具是注册表里的全部工具（固定顺序）。"""
    if turn.id is None:  # pragma: no cover
        raise ValueError("轮次还没有 ID")
    return ModelRequest(
        binding=binding,
        system=turn.system_prompt,
        messages=tuple(messages),
        tools=tuple(tools),
        tool_choice=tool_choice,
        max_output_tokens=max_output_tokens,
        trace=Trace(conversation_id=turn.conversation_id, turn_id=turn.id, step=step),
    )


def rebuild_requests(
    *,
    binding: ModelBinding,
    turn: Turn,
    history: Sequence[LogMessage],
    turn_messages: Sequence[LogMessage],
    tools: Sequence[ToolDefinition],
    max_output_tokens: int,
    max_steps: int,
) -> list[ModelRequest]:
    """只用数据库里的内容重建本轮发出的每一次请求（排查和黄金测试用）。"""
    requests: list[ModelRequest] = []
    for step in range(1, turn.steps + 1):
        assistant = next(
            (m for m in turn_messages if m.step == step and m.role == "assistant"), None
        )
        recorded = assistant.meta.get("toolChoice") if assistant is not None else None
        closing = recorded == "none" or (recorded is None and step > max_steps)
        choice: ToolChoice = "none" if closing else "auto"
        requests.append(
            build_request(
                binding=binding,
                turn=turn,
                messages=visible_messages(history, turn_messages, step),
                tools=tools,
                tool_choice=choice,
                max_output_tokens=max_output_tokens,
                step=step,
            )
        )
    return requests
