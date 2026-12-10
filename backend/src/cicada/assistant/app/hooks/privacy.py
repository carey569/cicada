"""``PrivacyGuardHook``（order 20）：联网搜索词里有个人信息时，先请用户确认再发出去。

- 号码类（手机号、身份证号、银行卡号、邮箱、车牌号）用规则识别；其余交给 ``PrivacyJudge``（快速模型）。
- 用户在这一轮消息里亲口说出的内容不算：他自己写进问题里，就是愿意拿去查。
- 模型判断失败或超时，也请用户确认（宁可多问一次）。
- 没有个人信息就直接放行，不打扰用户。
"""

import asyncio
import logging

from ...domain.privacy import SensitiveItem, find_personal_numbers, merge_items
from ..kernel.approvals import ApprovalRequest
from ..kernel.context import TurnContext
from ..kernel.hooks import AgentHook, PreparedCall, ToolDecision
from ..ports import PrivacyCheckFailed, PrivacyJudge
from ..tools.web import WebSearchArgs

logger = logging.getLogger(__name__)

QUESTION = "搜索词里可能有个人信息，要把它发给联网搜索吗？"
CHECK_FAILED_NOTE = "隐私检查没有完成，请自己看一下这个搜索词。"
DENIED_HINT = "可以去掉个人信息后再搜，或者直接用已有的信息回答。"
JUDGE_TIMEOUT_S = 10.0


class PrivacyGuardHook(AgentHook):
    """只管 ``web_search``：搜索词里有用户没亲口说过的个人信息时，返回 ``ask``。"""

    name = "privacy_guard"
    order = 20

    def __init__(self, judge: PrivacyJudge, *, timeout_s: float = JUDGE_TIMEOUT_S) -> None:
        self._judge = judge
        self._timeout_s = timeout_s

    async def before_tool(self, turn: TurnContext, call: PreparedCall) -> ToolDecision:
        """识别搜索词里的个人信息。"""
        if not isinstance(call.args, WebSearchArgs):
            return ToolDecision.allow()
        query = call.args.query
        judged, failed = await self._judge_query(query, turn)
        items = [
            item
            for item in merge_items(find_personal_numbers(query), judged)
            if item.text not in turn.user_text
        ]
        if failed and query.strip() in turn.user_text:
            failed = False
        if not items and not failed:
            return ToolDecision.allow()
        request = ApprovalRequest(
            question=QUESTION,
            content=query,
            items=tuple(items),
            note=CHECK_FAILED_NOTE if failed else "",
        )
        return ToolDecision.ask(DENIED_HINT, request)

    async def _judge_query(self, query: str, turn: TurnContext) -> tuple[list[SensitiveItem], bool]:
        """返回（模型找出的隐私，是否没判断成）。"""
        try:
            async with asyncio.timeout(self._timeout_s):
                return await self._judge.find(query, turn.conversation_id), False
        except (PrivacyCheckFailed, TimeoutError) as err:
            logger.warning("联网搜索词的隐私检查没有完成：%s", type(err).__name__)
            return [], True
