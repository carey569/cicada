"""记录相关的三个工具：``search_records``、``get_record``（只读）、``save_record``（写）。"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from ...domain.model import CitationRef
from ..kernel.citations import display_title
from ..kernel.context import TurnContext
from ..kernel.tools import (
    ContentSource,
    Doc,
    Length,
    MaxItems,
    Pattern,
    Range,
    ToolDomainError,
    ToolPermission,
    ToolResult,
    ToolSpec,
    make_tool,
)
from ..ports import RecordNotFound, RecordReminder, RecordSearch, RecordWriter
from ..timefmt import local_minute

type RecordKindName = Literal["text", "audio", "link", "image", "file"]

SNIPPET_MAX_CHARS = 300
READ_MAX_CHARS = 6000
"""``get_record`` 一次最多返回多少字正文。"""
NO_RESULT_HINT = "没有找到相关记录。可以换关键词或放宽时间范围再试；仍然没有就如实告诉用户。"
SAVED_NOTE = "已保存，后台会继续整理（标题、标签、提醒识别）"
REMINDER_STATUS_TEXT = {
    "active": "进行中",
    "fired": "已提醒，待完成",
    "missed": "已错过",
    "done": "已完成",
    "cancelled": "已取消",
}
UNKNOWN_STATUS_TEXT = "状态未知"
EXTERNAL_KINDS = frozenset({"link", "image", "file"})
"""内容来自外部的记录类型（网页、图片识别的文字、文件）；文字和语音转写是用户自己说的。"""


def record_sources(kinds: Iterable[str]) -> frozenset[ContentSource]:
    """结果里有记录内容就是 ``PRIVATE``；其中有网页、图片、文件类的再加上 ``EXTERNAL``。"""
    found = set(kinds)
    if not found:
        return frozenset()
    if found & EXTERNAL_KINDS:
        return frozenset({ContentSource.PRIVATE, ContentSource.EXTERNAL})
    return frozenset({ContentSource.PRIVATE})


@dataclass(frozen=True)
class SearchRecordsArgs:
    """``search_records`` 的参数。"""

    query: Annotated[str, Doc("检索词：关键词或一句话"), Length(1, 200)]
    kinds: Annotated[tuple[RecordKindName, ...] | None, Doc("只查这些类型；不填表示全部")] = None
    since: Annotated[datetime | None, Doc("只查这个时间之后的记录，带时区的 ISO 8601")] = None
    until: Annotated[datetime | None, Doc("只查这个时间之前的记录，带时区的 ISO 8601")] = None
    limit: Annotated[int, Doc("最多返回几条"), Range(1, 20)] = 8


@dataclass(frozen=True)
class GetRecordArgs:
    """``get_record`` 的参数。"""

    id: Annotated[str, Doc("记录 id"), Pattern("^[0-9]+$")]
    offset: Annotated[int, Doc("从正文第几个字开始读"), Range(min=0)] = 0


@dataclass(frozen=True)
class SaveRecordArgs:
    """``save_record`` 的参数。"""

    text: Annotated[str, Doc("要保存的内容，保留用户提供的事实，不要改写"), Length(1, 20000)]
    tags: Annotated[tuple[Annotated[str, Length(max=20)], ...] | None, MaxItems(5)] = None


def created_reminders(reminders: Sequence[RecordReminder], timezone: str) -> list[object]:
    """由记录创建的提醒（结果里的 ``remindersCreated``）。

    ``summary`` 形如「整理黄山的照片 · 2026-12-16 20:00 星期三 · 进行中」，时间换成用户时区：
    还在进行中的是下一次提醒的时间，其它状态是设定的提醒时间。
    """
    items: list[object] = []
    for reminder in reminders:
        when = local_minute(reminder.next_fire_at or reminder.fire_at, timezone)
        status = REMINDER_STATUS_TEXT.get(reminder.status or "", UNKNOWN_STATUS_TEXT)
        parts = [reminder.title, when, status]
        if reminder.rrule:
            parts.append(f"重复：{reminder.rrule}")
        items.append(
            {
                "id": reminder.reminder_id,
                "summary": " · ".join(parts),
                "status": reminder.status,
                "auto": reminder.auto,
            }
        )
    return items


def search_records_tool(search: RecordSearch) -> ToolSpec:
    """``search_records``：混合检索用户的全部记录。"""

    async def handle(turn: TurnContext, args: SearchRecordsArgs) -> ToolResult:
        hits = await search.search(
            args.query,
            kinds=list(args.kinds) if args.kinds else None,
            since=args.since,
            until=args.until,
            limit=args.limit,
        )
        results: list[object] = []
        records: list[CitationRef] = []
        for hit in hits:
            snippet = hit.snippet[:SNIPPET_MAX_CHARS]
            result: dict[str, object] = {
                "id": hit.record_id,
                "kind": hit.kind,
                "title": hit.title,
                "snippet": snippet,
                "createdAt": local_minute(hit.created_at, turn.timezone),
            }
            if hit.reminders:
                result["remindersCreated"] = created_reminders(hit.reminders, turn.timezone)
            results.append(result)
            records.append(
                CitationRef(
                    record_id=hit.record_id,
                    kind=hit.kind,
                    title=display_title(hit.title, snippet, hit.record_id),
                    snippet=snippet,
                    created_at=hit.created_at,
                )
            )
        payload: dict[str, object] = {"results": results, "count": len(results)}
        if not results:
            payload["hint"] = NO_RESULT_HINT
        return ToolResult(
            payload=payload,
            records=tuple(records),
            sources=record_sources(hit.kind for hit in hits),
        )

    return make_tool(
        name="search_records",
        description=(
            "在用户的全部记录（文字、语音转写、网页、图片识别结果、文件）中检索。"
            "凡是问到用户自己的经历、计划、想法、看过的资料，都先用它查。"
            "一次没找到可以换关键词或调整时间范围再查。"
            "remindersCreated 是由这条记录创建好的提醒及其当前状态。"
        ),
        args_type=SearchRecordsArgs,
        permission=ToolPermission.READ,
        label=lambda a: f"正在检索记录：{a.query}",
        fallback_label="正在检索记录",
        handler=handle,
    )


def get_record_tool(search: RecordSearch) -> ToolSpec:
    """``get_record``：读一条记录的完整内容（分段）。"""

    async def handle(turn: TurnContext, args: GetRecordArgs) -> ToolResult:
        try:
            content = await search.get(args.id, args.offset, READ_MAX_CHARS)
        except RecordNotFound as err:
            raise ToolDomainError("RECORD_NOT_FOUND", f"记录 {args.id} 不存在或已删除") from err
        text = content.text[:READ_MAX_CHARS]
        next_offset = content.next_offset
        if next_offset is None and content.offset + len(text) < content.total_chars:
            next_offset = content.offset + len(text)
        payload: dict[str, object] = {
            "id": content.record_id,
            "kind": content.kind,
            "title": content.title,
            "createdAt": local_minute(content.created_at, turn.timezone),
            "sourceUrl": content.source_url,
            "content": text,
            "offset": content.offset,
            "nextOffset": next_offset,
            "totalLength": content.total_chars,
        }
        if content.reminders:
            payload["remindersCreated"] = created_reminders(content.reminders, turn.timezone)
        snippet = text[:120]
        ref = CitationRef(
            record_id=content.record_id,
            kind=content.kind,
            title=display_title(content.title, snippet, content.record_id),
            snippet=snippet,
            created_at=content.created_at,
        )
        return ToolResult(payload=payload, records=(ref,), sources=record_sources([content.kind]))

    return make_tool(
        name="get_record",
        description=(
            "读取一条记录的完整内容。检索结果的片段不够用时再调用；长内容分段返回，用 nextOffset 继续读。"
            "remindersCreated 是由这条记录创建好的提醒及其当前状态。"
        ),
        args_type=GetRecordArgs,
        permission=ToolPermission.READ,
        label=lambda a: f"正在读取记录 #{a.id}",
        fallback_label="正在读取记录",
        handler=handle,
    )


def save_record_tool(writer: RecordWriter) -> ToolSpec:
    """``save_record``：用户明确要求「记一下」时保存为一条记录。"""

    async def handle(turn: TurnContext, args: SaveRecordArgs) -> ToolResult:
        ref = await writer.save_text(args.text, list(args.tags) if args.tags else None)
        snippet = args.text[:120]
        cited = CitationRef(
            record_id=ref.record_id,
            kind=ref.kind,
            title=display_title(ref.title, snippet, ref.record_id),
            snippet=snippet,
            created_at=turn.started_at,
        )
        return ToolResult(
            payload={"id": ref.record_id, "status": "saved", "note": SAVED_NOTE},
            records=(cited,),
        )

    return make_tool(
        name="save_record",
        description=(
            "把用户要求记下的内容保存为一条记录。只在用户明确说『记一下』『帮我记住』『存起来』时使用，"
            "不要主动保存对话。"
        ),
        args_type=SaveRecordArgs,
        permission=ToolPermission.WRITE_OWN,
        label=lambda a: "正在保存记录",
        fallback_label="正在保存记录",
        handler=handle,
    )
