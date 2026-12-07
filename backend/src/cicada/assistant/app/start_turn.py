"""用例 ``StartTurn``（详细设计 §7.2）：校验、加锁、写用户消息，一个事务。

1. 读会话（加行锁），不存在 → ``ConversationNotFoundError``；幂等键用过 → ``DuplicateTurnError``；
   绑定的模型不可用 → ``ModelUnavailableError``。
2. 该会话心跳超时的 running 轮次标为 ``failed / interrupted``。
3. 插入新的 ``turns`` 行；唯一索引冲突 → ``TurnInProgressError``（或幂等键冲突）。
4. 判断是否截断历史（§3.4），渲染系统提示和注入块，写入用户消息（step 0）。
"""

from dataclasses import dataclass
from datetime import timedelta

from ..domain.errors import DuplicateTurnError, ModelUnavailableError, TurnInProgressError
from ..domain.history import plan_truncation
from ..domain.model import (
    Conversation,
    ConversationId,
    LogMessage,
    Role,
    Turn,
    TurnId,
    validate_message_text,
)
from .kernel.components import AgentComponents
from .kernel.prompt import PromptInput, render_system_prompt, render_user_message
from .ports import Clock, ModelCatalog, UnitOfWork, UnitOfWorkFactory, UserSettings

STALE_AFTER = timedelta(minutes=2)
"""running 轮次的心跳超过它就视为进程中断留下的半截轮次。"""
INTERRUPTED_MESSAGE = "回答中断（服务重启或连接超时），请重试"


@dataclass(frozen=True)
class StartTurnCommand:
    """发一条消息。"""

    conversation_id: ConversationId
    text: str
    idempotency_key: str | None = None


@dataclass(frozen=True)
class StartedTurn:
    """新开始的一轮：运行它需要的全部信息。"""

    conversation: Conversation
    turn: Turn
    user_message: LogMessage
    user_text: str
    timezone: str
    truncated: bool = False
    truncated_from: TurnId | None = None

    @property
    def turn_id(self) -> TurnId:
        """轮次 ID。"""
        if self.turn.id is None:  # pragma: no cover
            raise RuntimeError("轮次还没有 ID")
        return self.turn.id


class StartTurn:
    """开始一轮对话（不运行它；运行由 ``TurnSupervisor`` 在后台完成）。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        components: AgentComponents,
        catalog: ModelCatalog,
        settings: UserSettings,
        clock: Clock,
        *,
        history_budget_tokens: int,
        stale_after: timedelta = STALE_AFTER,
    ) -> None:
        self._uow = uow
        self._components = components
        self._catalog = catalog
        self._settings = settings
        self._clock = clock
        self._budget = history_budget_tokens
        self._stale_after = stale_after

    async def __call__(self, cmd: StartTurnCommand) -> StartedTurn:
        """执行。

        Raises:
            InvalidMessageError: 消息为空或过长。
            ConversationNotFoundError: 会话不存在或已删除。
            DuplicateTurnError: 同一个幂等键已经发起过。
            ModelUnavailableError: 会话绑定的模型已经不可用。
            TurnInProgressError: 该会话已有进行中的轮次。
        """
        text = validate_message_text(cmd.text)
        timezone = await self._settings.timezone_name()
        now = self._clock.now()
        async with self._uow() as uow:
            conversation = await uow.conversations.get(cmd.conversation_id, for_update=True)
            if cmd.idempotency_key is not None:
                await self._check_duplicate(uow, cmd.conversation_id, cmd.idempotency_key)
            if not self._catalog.is_available(conversation.binding):
                raise ModelUnavailableError("会话绑定的模型已经不可用，请新建对话")
            await uow.turns.reclaim_stale(
                now - self._stale_after, now, conversation_id=cmd.conversation_id
            )

            prompt = PromptInput(
                conversation_id=cmd.conversation_id, now=now, timezone=timezone, user_text=text
            )
            system = await render_system_prompt(self._components.fragments, prompt)
            turn = await uow.turns.add(
                Turn.start(
                    cmd.conversation_id,
                    system_prompt=system,
                    tools_digest=self._components.tools.digest,
                    idempotency_key=cmd.idempotency_key,
                    now=now,
                )
            )
            if turn is None or turn.id is None:
                if cmd.idempotency_key is not None:
                    await self._check_duplicate(uow, cmd.conversation_id, cmd.idempotency_key)
                raise TurnInProgressError(cmd.conversation_id)

            truncated, truncated_from = await self._truncate(uow, conversation, turn.id)
            conversation.start_turn(text, now)
            await uow.conversations.save(conversation)
            content = await render_user_message(self._components.context_providers, prompt)
            message = await uow.messages.add(
                LogMessage(
                    conversation_id=cmd.conversation_id,
                    turn_id=turn.id,
                    step=0,
                    role=Role.USER,
                    text=content,
                    meta={
                        "userText": text,
                        "now": now.isoformat().replace("+00:00", "Z"),
                        "timezone": timezone,
                    },
                )
            )
            await uow.commit()
        return StartedTurn(
            conversation=conversation,
            turn=turn,
            user_message=message,
            user_text=text,
            timezone=timezone,
            truncated=truncated,
            truncated_from=truncated_from,
        )

    @staticmethod
    async def _check_duplicate(uow: UnitOfWork, conversation_id: ConversationId, key: str) -> None:
        existing = await uow.turns.find_by_idempotency_key(conversation_id, key)
        if existing is not None and existing.id is not None:
            raise DuplicateTurnError(existing.id)

    async def _truncate(
        self, uow: UnitOfWork, conversation: Conversation, turn_id: TurnId
    ) -> tuple[bool, TurnId | None]:
        """上一轮最后一次请求的输入 token 超过预算时，把起点前移（§3.4）。"""
        if conversation.id is None:  # pragma: no cover
            return False, None
        last = await uow.turns.last_completed(conversation.id, before=turn_id)
        if last is None or last.last_input_tokens <= self._budget:
            return False, None
        sizes = await uow.turns.completed_sizes(
            conversation.id, conversation.context_start_turn_id, turn_id
        )
        start = plan_truncation(
            last_input_tokens=last.last_input_tokens,
            budget_tokens=self._budget,
            turns=sizes,
            new_turn_id=turn_id,
        )
        if start is None or start == conversation.context_start_turn_id:
            return False, None
        previous = conversation.move_context_start(start, self._clock.now())
        return True, previous
