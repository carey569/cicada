"""``TitleGenerator`` 的实现：``fast`` 角色的非流式调用（详细设计 §9.2）。"""

from cicada.assistant.domain.model import ConversationId
from cicada.platform.llm import CallContext, ChatRequest, ModelRouter, SystemMessage, UserMessage

PURPOSE = "assistant.title"
TITLE_PROMPT = "用不超过 12 个字概括这段对话的主题。只输出标题本身，不要标点和引号。"
MAX_OUTPUT_TOKENS = 64
_STRIP = " \t\r\n\"'“”‘’「」『』《》【】。，、！？!?.,:：;；"


class EmptyTitleError(ValueError):
    """模型没有给出标题。"""


def clean_title(raw: str) -> str:
    """只取第一行，去掉首尾的引号和标点。"""
    lines = [line for line in raw.strip().splitlines() if line.strip()]
    if not lines:
        return ""
    title = lines[0].strip(_STRIP)
    if title.startswith("标题"):
        title = title.removeprefix("标题").strip(_STRIP)
    return title


class RouterTitleGenerator:
    """``fast`` 角色概括会话标题（这次调用照常记入 ``llm_calls``）。"""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    async def generate(self, conversation_id: ConversationId, user_text: str, answer: str) -> str:
        """返回清理过的标题。

        Raises:
            EmptyTitleError: 模型没有给出标题。
            LLMError: 模型调用失败。
        """
        request = ChatRequest(
            messages=(
                SystemMessage(content=TITLE_PROMPT),
                UserMessage(content=f"用户：{user_text}\n\n回答：{answer}"),
            ),
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )
        result = await self._router.chat("fast").complete(
            request, CallContext(purpose=PURPOSE, conversation_id=conversation_id)
        )
        title = clean_title(result.message.content or "")
        if not title:
            raise EmptyTitleError("模型没有给出标题")
        return title
