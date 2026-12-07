"""用例：生成会话标题（详细设计 §9.2）。

第一轮完成后在后台用 ``fast`` 角色概括：输入是用户原话和回答前 500 字，结果只写 ``conversations.title``，
不经过会话日志（这次模型调用照常记入 ``llm_calls``）。生成失败只记日志，标题保持草稿；
用户手动改过的标题不再自动覆盖。
"""

import logging

from ..domain.model import ConversationId
from .ports import Clock, TitleGenerator, UnitOfWorkFactory

logger = logging.getLogger(__name__)

ANSWER_CHARS = 500


class GenerateTitle:
    """生成并写入自动标题。"""

    def __init__(self, uow: UnitOfWorkFactory, titles: TitleGenerator, clock: Clock) -> None:
        self._uow = uow
        self._titles = titles
        self._clock = clock

    async def __call__(self, conversation_id: ConversationId, user_text: str, answer: str) -> bool:
        """返回是否写入了新标题。模型调用不在事务里。"""
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id)
        if not conversation.wants_auto_title:
            return False
        title = await self._titles.generate(conversation_id, user_text, answer[:ANSWER_CHARS])
        async with self._uow() as uow:
            conversation = await uow.conversations.get(conversation_id, for_update=True)
            if not conversation.apply_auto_title(title, self._clock.now()):
                return False
            await uow.conversations.save(conversation)
            await uow.commit()
        logger.info("会话 %s 生成了标题", conversation_id)
        return True
