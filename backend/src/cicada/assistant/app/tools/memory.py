"""Phase 1 对话组件：画像片段、准则片段，以及 ``search_memories`` / ``remember`` 工具（自进化详细设计 §2.7–2.8、§3.2）。"""

from dataclasses import dataclass
from typing import Annotated, Literal

from ..kernel.context import TurnContext
from ..kernel.prompt import PromptInput
from ..kernel.tools import (
    Doc,
    Length,
    Range,
    ToolPermission,
    ToolResult,
    ToolSpec,
    make_tool,
)
from ..ports import GuidelineProvider, MemorySearch, MemoryWriter, ProfileProvider

type MemoryKindName = Literal["fact", "preference", "goal", "person", "habit_pattern", "value"]


class ProfileFragment:
    """片段 ``profile``（order 100）：每天最多变一次，注入用户画像。"""

    key = "profile"
    order = 100

    def __init__(self, provider: ProfileProvider) -> None:
        self._provider = provider

    async def render(self, prompt: PromptInput) -> str | None:
        """渲染画像片段；无内容时返回 None。"""
        snapshot = await self._provider.current()
        if snapshot is None or not snapshot.content_md.strip():
            return None
        return (
            "## 关于用户（画像）\n"
            "以下是根据用户过去的记录整理的画像，可能过时；与用户当下的说法冲突时，以用户当下的说法为准。\n\n"
            f"{snapshot.content_md.strip()}"
        )


class GuidelinesFragment:
    """片段 ``guidelines``（order 200）：用户明确要求的回答 / 提醒准则。"""

    key = "guidelines"
    order = 200

    def __init__(self, provider: GuidelineProvider) -> None:
        self._provider = provider

    async def render(self, prompt: PromptInput) -> str | None:
        """渲染准则片段；没有生效准则时返回 None。"""
        rules = [
            r.strip()
            for r in await self._provider.active(("global", "chat", "reminder"))
            if r.strip()
        ]
        if not rules:
            return None
        bullets = "\n".join(f"- {r}" for r in rules)
        return f"## 用户希望你这样做\n{bullets}"


@dataclass(frozen=True)
class SearchMemoriesArgs:
    """``search_memories`` 参数。"""

    query: Annotated[str, Doc("要找什么，用自然语言"), Length(1, 200)]
    kinds: Annotated[tuple[MemoryKindName, ...] | None, Doc("只查这些类型；不填表示全部")] = None
    limit: Annotated[int, Doc("最多返回几条（默认 8，最多 20）"), Range(1, 20)] = 8


@dataclass(frozen=True)
class RememberArgs:
    """``remember`` 参数。"""

    content: Annotated[str, Doc("一句第三人称陈述，如「用户不吃香菜」"), Length(1, 300)]
    kind: Annotated[
        MemoryKindName, Doc("记忆类型：fact/preference/goal/person/habit_pattern/value")
    ]


def search_memories_tool(searcher: MemorySearch) -> ToolSpec:
    """创建 ``search_memories`` 只读工具。"""

    async def handle(_turn: TurnContext, args: SearchMemoriesArgs) -> ToolResult:
        hits = await searcher.search(args.query, kinds=args.kinds, limit=args.limit)
        if not hits:
            return ToolResult(payload={"memories": [], "note": "没有找到相关的长期记忆。"})
        return ToolResult(
            payload={
                "memories": [
                    {
                        "memoryId": h.memory_id,
                        "kind": h.kind,
                        "content": h.content,
                        "confidence": round(h.confidence, 2),
                        "pinned": h.pinned,
                        "validFrom": h.valid_from.isoformat() if h.valid_from else None,
                    }
                    for h in hits
                ]
            }
        )

    return make_tool(
        name="search_memories",
        description=(
            "检索关于用户本人的长期记忆（身份、关系、偏好、目标、作息、价值观）。"
            "回答涉及用户个人情况、需要了解用户偏好时使用。查具体原始笔记用 search_records。"
        ),
        args_type=SearchMemoriesArgs,
        permission=ToolPermission.READ,
        label=lambda a: f"查阅记忆：{a.query[:20]}",
        fallback_label="正在查阅记忆",
        handler=handle,
    )


def remember_tool(writer: MemoryWriter) -> ToolSpec:
    """创建 ``remember`` 写工具。"""

    async def handle(_turn: TurnContext, args: RememberArgs) -> ToolResult:
        saved = await writer.remember(args.content, kind=args.kind)
        payload: dict[str, object] = {
            "memoryId": saved.memory_id,
            "content": saved.content,
            "pinned": True,
        }
        if saved.superseded_ids:
            payload["supersededIds"] = list(saved.superseded_ids)
            payload["note"] = "已记下为固定记忆，并更新了此前冲突的旧记忆。"
        else:
            payload["note"] = "已记下为固定记忆。"
        return ToolResult(payload=payload)

    return make_tool(
        name="remember",
        description=(
            "用户明确要求记住某件关于自己的事时使用（如「记住我不吃香菜」）。"
            "写成一句第三人称陈述。记下后会成为固定记忆。"
        ),
        args_type=RememberArgs,
        permission=ToolPermission.WRITE_OWN,
        label=lambda a: f"记住：{a.content[:20]}",
        fallback_label="正在记住这条信息",
        handler=handle,
    )
