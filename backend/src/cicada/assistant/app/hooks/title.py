"""``TitleHook``（order 90）：会话还没有自动标题时，本轮完成后在后台生成标题，不阻塞 ``done``。"""

from ...domain.model import TurnStatus
from ..generate_title import GenerateTitle
from ..kernel.context import TurnContext
from ..kernel.hooks import AgentHook, TurnOutcome
from ..ports import BackgroundTasks


class TitleHook(AgentHook):
    """完成的轮次触发标题生成。"""

    name = "title"
    order = 90

    def __init__(self, generate: GenerateTitle, background: BackgroundTasks) -> None:
        self._generate = generate
        self._background = background

    async def turn_end(self, turn: TurnContext, outcome: TurnOutcome) -> None:
        """只有完成的轮次、且会话还没有自动标题时才生成。"""
        if outcome.status is not TurnStatus.COMPLETED or not turn.conversation.wants_auto_title:
            return
        conversation_id = turn.conversation_id
        user_text = turn.user_text
        answer = turn.answer

        async def run() -> None:
            await self._generate(conversation_id, user_text, answer)

        self._background.spawn(f"title-{conversation_id}", run)
