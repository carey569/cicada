"""``ExternalSendGuardHook``（order 20）：防止外部内容诱导模型把用户的记录经联网搜索发出去。

把参数发给外部服务的工具（``ToolPermission.EXTERNAL``，目前只有 ``web_search``）是唯一的外发渠道。
泄露要同时具备两样：上下文里有可能夹带「指令」的外部内容（网页、文件、图片类记录，联网搜索结果），
和值得偷的用户记录内容。两样同时出现在这个会话里（之前的轮次也算，它们都在模型的上下文里）时，
不再允许外发；只有其中一样时照常放行。另外每轮最多外发 ``max_per_turn`` 次。

判断依据是工具消息的 ``meta.sources``（循环按 ``ToolResult.sources`` 写入）。加上这个字段之前写下的
记录工具结果没有 ``sources``，按最保守的情况处理（既有记录内容，也可能有外部内容）。
"""

from collections.abc import Iterable

from ...domain.model import LogMessage, Role
from ..kernel.context import TurnContext
from ..kernel.hooks import AgentHook, PreparedCall, ToolDecision
from ..kernel.tools import ContentSource, ToolPermission

LEGACY_RECORD_TOOLS = frozenset({"search_records", "get_record"})
MIXED_REASON = (
    "为防止外部内容诱导把用户的记录发到网上，这个对话里已经同时出现了用户的记录内容和外部内容"
    "（网页、文件、图片类记录或联网搜索结果），不能再联网搜索。请根据已有信息回答，"
    "并告诉用户：需要联网查的话，请新开一个对话再问。"
)


def limit_reason(limit: int) -> str:
    """超过每轮次数上限时给模型的原因。"""
    return f"本轮已经联网搜索 {limit} 次，不能再搜了，请根据已有结果回答。"


def context_sources(messages: Iterable[LogMessage]) -> set[ContentSource]:
    """模型上下文里已经出现过的内容来源。"""
    found: set[ContentSource] = set()
    for message in messages:
        if message.role is not Role.TOOL:
            continue
        sources = message.meta.get("sources")
        if isinstance(sources, list):
            found.update(ContentSource(s) for s in sources if s in ContentSource)
        elif message.meta.get("tool") in LEGACY_RECORD_TOOLS and message.meta.get("ok") is True:
            found.update(ContentSource)
    return found


class ExternalSendGuardHook(AgentHook):
    """外发类工具：上下文里同时有外部内容和用户记录时拒绝；每轮最多 ``max_per_turn`` 次。"""

    name = "external_guard"
    order = 20

    def __init__(self, max_per_turn: int) -> None:
        self._max_per_turn = max_per_turn

    async def before_tool(self, turn: TurnContext, call: PreparedCall) -> ToolDecision:
        """只管 ``EXTERNAL`` 权限的工具。"""
        if call.spec is None or call.spec.permission is not ToolPermission.EXTERNAL:
            return ToolDecision.allow()
        if turn.tools_called[call.name] >= self._max_per_turn:
            return ToolDecision.deny(limit_reason(self._max_per_turn))
        sources = context_sources([*turn.history, *turn.messages])
        if {ContentSource.PRIVATE, ContentSource.EXTERNAL} <= sources:
            return ToolDecision.deny(MIXED_REASON)
        return ToolDecision.allow()
