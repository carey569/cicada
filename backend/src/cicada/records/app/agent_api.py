"""给 assistant 用的四个入口（``agent.search``、``agent.read``、``agent.capture_text``、``agent.update_record``）。

和 HTTP 接口走同一组用例，结果转换成 ``agent_views`` 里只含标准库类型的数据。
"""

from collections.abc import Sequence
from datetime import datetime

from ..domain.errors import InvalidRecordError
from ..domain.model import ProcessingStatus, RecordKind, RecordOrigin
from .agent_views import RecordContentView, RecordHitView, RecordRefView, RecordReminderView
from .capture_text import CaptureText, CaptureTextCommand
from .get_record import GetRecord, GetRecordQuery
from .search_records import SearchQuery, SearchRecords
from .update_record import UpdateRecordCommand, UpdateRecordTags
from .views import ReminderLinkView

MAX_SNIPPET_CHARS = 300
MAX_LIMIT = 50
MAX_READ_CHARS = 20_000


def _kinds(kinds: Sequence[str] | None) -> tuple[RecordKind, ...]:
    if not kinds:
        return ()
    try:
        return tuple(RecordKind(k) for k in kinds)
    except ValueError as err:
        raise InvalidRecordError(f"不认识的记录类型: {list(kinds)}") from err


def _reminders(links: Sequence[ReminderLinkView]) -> tuple[RecordReminderView, ...]:
    """记录详情里的提醒（已带上 reminders 那边的当前状态）→ 导出类型。"""
    return tuple(
        RecordReminderView(
            reminder_id=link.reminder_id,
            title=link.title,
            status=link.status,
            fire_at=link.fire_at,
            next_fire_at=link.next_fire_at,
            rrule=link.rrule,
            auto=link.auto,
        )
        for link in links
    )


class AgentSearch:
    """混合检索，只返回加工完成、未删除的记录；每条带上由它创建的提醒及当前状态。"""

    def __init__(self, search: SearchRecords) -> None:
        self._search = search

    async def __call__(
        self,
        query: str,
        *,
        kinds: Sequence[str] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 8,
    ) -> list[RecordHitView]:
        """检索。

        Raises:
            InvalidRecordError: 搜索词为空、类型不认识、时间没带时区。
        """
        result = await self._search(
            SearchQuery(
                q=query,
                kinds=_kinds(kinds),
                since=since,
                until=until,
                statuses=(ProcessingStatus.READY,),
                page=1,
                page_size=min(max(limit, 1), MAX_LIMIT),
            )
        )
        return [
            RecordHitView(
                record_id=hit.record.id,
                kind=hit.record.kind.value,
                title=hit.record.title,
                snippet=hit.match.snippet[:MAX_SNIPPET_CHARS],
                created_at=hit.record.captured_at,
                score=hit.match.score,
                reminders=_reminders(hit.record.reminders),
            )
            for hit in result.items
        ]


class AgentRead:
    """读一条记录的正文（分段），带上由它创建的提醒及当前状态。"""

    def __init__(self, get: GetRecord) -> None:
        self._get = get

    async def __call__(
        self, record_id: int, *, offset: int = 0, max_chars: int = 4000
    ) -> RecordContentView:
        """读。

        Raises:
            RecordNotFoundError: 记录不存在或已删除。
        """
        detail = await self._get(
            GetRecordQuery(
                record_id=record_id,
                content_offset=max(offset, 0),
                content_limit=min(max(max_chars, 1), MAX_READ_CHARS),
            )
        )
        record = detail.record
        return RecordContentView(
            record_id=record.id,
            kind=record.kind.value,
            title=record.title,
            text=detail.content,
            offset=detail.content_offset,
            next_offset=detail.content_next_offset,
            total_chars=detail.content_total_chars,
            created_at=record.captured_at,
            source_url=record.source_url,
            reminders=_reminders(record.reminders),
            note=record.note,
        )


class AgentCaptureText:
    """对话里「记一下」：和 ``POST /records`` 走同一个用例，入队加工。"""

    def __init__(self, capture: CaptureText) -> None:
        self._capture = capture

    async def __call__(
        self, text: str, *, tags: Sequence[str] | None = None, origin: str = "chat"
    ) -> RecordRefView:
        """记下一段文字。

        Raises:
            InvalidRecordError: 文字为空、超长、来源不认识、标签太多。
        """
        try:
            source = RecordOrigin(origin)
        except ValueError as err:
            raise InvalidRecordError(f"不认识的来源: {origin}") from err
        result = await self._capture(CaptureTextCommand(text=text, origin=source, tags=tags))
        record = result.record
        return RecordRefView(record_id=record.id, kind=record.kind.value, title=record.title)


class AgentUpdateRecord:
    """对话里修改已有记录：追加补充内容、改标题或标签。"""

    def __init__(self, update: UpdateRecordTags) -> None:
        self._update = update

    async def __call__(
        self,
        record_id: int,
        *,
        append_note: str | None = None,
        title: str | None = None,
        tags: Sequence[str] | None = None,
    ) -> RecordRefView:
        """修改一条记录。

        Raises:
            RecordNotFoundError: 记录不存在或已删除。
            InvalidRecordError: 没有要改的字段、参数不合法，或记录还没处理完成。
        """
        view = await self._update(
            UpdateRecordCommand(
                record_id=record_id, title=title, tags=tags, append_note=append_note
            )
        )
        return RecordRefView(record_id=view.id, kind=view.kind.value, title=view.title)
