"""记录接口的请求、响应模型及转换函数（详细设计 §10）。JSON 字段 camelCase，ID 是字符串。"""

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, Field

from cicada.platform.api import ApiModel
from cicada.records.app.views import (
    DeleteResult,
    RecordDetail,
    RecordListResult,
    RecordView,
    ReminderLinkView,
    ReminderSuggestionView,
    SearchHit,
    SearchResult,
)

type Kind = Literal["text", "link", "audio", "image", "file", "insight"]
type Status = Literal["pending", "processing", "ready", "failed"]


class CreateRecordIn(ApiModel):
    """新建文字或链接记录。"""

    text: str = Field(description="文字；整段恰好一个 http(s) 链接时自动判为链接记录")
    captured_at: AwareDatetime | None = Field(
        None, description="用户记下的时间（离线补传时带上）；为空用服务器时间"
    )


class UpdateRecordIn(ApiModel):
    """修改标题和 / 或标签。原文、类型、URL、文件不能改（出现即 ``RECORD_CONTENT_IMMUTABLE``）。"""

    title: str | None = Field(None, description="标题（1–200 字）")
    tags: list[str] | None = Field(None, description="标签（最多 10 个，会规范化）")
    raw_text: Any = Field(None, description="不可修改", exclude=True)
    content: Any = Field(None, description="不可修改", exclude=True)
    kind: Any = Field(None, description="不可修改", exclude=True)
    source_url: Any = Field(None, description="不可修改", exclude=True)
    file: Any = Field(None, description="不可修改", exclude=True)

    def immutable_fields(self) -> list[str]:
        """请求里出现了的不可修改字段（camelCase）。"""
        names = {
            "raw_text": "rawText",
            "content": "content",
            "kind": "kind",
            "source_url": "sourceUrl",
            "file": "file",
        }
        return [alias for name, alias in names.items() if name in self.model_fields_set]


class FileOut(ApiModel):
    """记录的原文件。"""

    name: str | None
    mime: str = Field(description="按文件头识别出的真实类型")
    size: int = Field(description="字节数")
    url: str = Field(description="下载地址")


class ErrorOut(ApiModel):
    """最近一次失败的原因。"""

    code: str = Field(
        description="AUDIO_TOO_LONG、UNSUPPORTED_MEDIA_TYPE、RECORD_FILE_MISSING、RECORD_PROCESSING_FAILED"
    )
    message: str


class LinkedReminderOut(ApiModel):
    """由这条记录创建的提醒（自动创建或采纳建议创建）及其当前状态。"""

    reminder_id: str
    title: str
    status: str | None = Field(
        description="提醒的当前状态：active、fired、missed、done、cancelled（已取消的也能区分）；"
        "提醒服务不可用时为 null"
    )
    fire_at: datetime
    next_fire_at: datetime | None
    rrule: str | None
    auto: bool = Field(description="true：加工时自动创建；false：用户采纳建议创建")

    @classmethod
    def from_view(cls, view: ReminderLinkView) -> "LinkedReminderOut":
        """结果对象 → 响应。"""
        return cls(
            reminder_id=str(view.reminder_id),
            title=view.title,
            status=view.status,
            fire_at=view.fire_at,
            next_fire_at=view.next_fire_at,
            rrule=view.rrule,
            auto=view.auto,
        )


class ReminderSuggestionOut(ApiModel):
    """提醒建议：用户点「设为提醒」才创建（``POST .../reminder-suggestions/{id}/accept``）。"""

    id: str = Field(description="建议 ID")
    title: str
    fire_at: datetime = Field(description="模型给出的时间（重复提醒是第一次的参考时间）")
    rrule: str | None
    next_fire_at: datetime | None = Field(
        description="采纳后第一次提醒的时间：按规则算，农历日期以规则为准；单次提醒同 fireAt；"
        "已采纳（看 reminders 里对应的提醒）或算不出时为 null"
    )
    note: str
    confidence: float
    evidence: str = Field(description="原文中对应的那句话")
    reason: str | None = Field(description="为什么没有自动创建（例如来自网页内容、超出数量）")
    accepted: bool = Field(description="是否已采纳")
    reminder_id: str | None = Field(description="采纳后创建的提醒 ID")

    @classmethod
    def from_view(cls, view: ReminderSuggestionView) -> "ReminderSuggestionOut":
        """结果对象 → 响应。"""
        return cls(
            id=view.suggestion_id,
            title=view.title,
            fire_at=view.fire_at,
            rrule=view.rrule,
            next_fire_at=view.next_fire_at,
            note=view.note,
            confidence=view.confidence,
            evidence=view.evidence,
            reason=view.reason,
            accepted=view.accepted,
            reminder_id=None if view.reminder_id is None else str(view.reminder_id),
        )


class AlbumLinkOut(ApiModel):
    """记录所在的相册。"""

    id: str
    title: str


class RecordOut(ApiModel):
    """记录视图（列表、详情、创建共用；不含正文）。"""

    id: str
    kind: Kind
    origin: Literal["capture", "chat", "photo_sync", "reflection"]
    raw_text: str = Field(description="原文（不可变）")
    note: str = Field(
        description="附言：链接类是原文去掉 URL，文件类是上传时附的文字；"
        "通过对话补充的内容也会追加在这里（原文不变）"
    )
    source_url: str | None
    file: FileOut | None
    title: str | None
    summary: str | None
    tags: list[str]
    status: Status
    warnings: list[str] = Field(description="警告代码，如 link_fetch_failed、embedding_failed")
    error: ErrorOut | None
    retryable: bool = Field(description="能否调用重试接口")
    reminders: list[LinkedReminderOut]
    reminder_suggestions: list[ReminderSuggestionOut]
    captured_at: datetime
    created_at: datetime | None
    processed_at: datetime | None
    taken_at: datetime | None = Field(description="拍摄时间（照片 EXIF）；没有时为 null")
    album: AlbumLinkOut | None = Field(description="所在相册；不在相册里时为 null")

    @classmethod
    def from_view(cls, view: RecordView) -> "RecordOut":
        """结果对象 → 响应。"""
        return cls(**_record_fields(view))


def _record_fields(view: RecordView) -> dict[str, Any]:
    return {
        "id": str(view.id),
        "kind": view.kind.value,
        "origin": view.origin.value,
        "raw_text": view.raw_text,
        "note": view.note,
        "source_url": view.source_url,
        "file": None
        if view.file is None
        else FileOut(
            name=view.file.name,
            mime=view.file.mime,
            size=view.file.size,
            url=f"/api/v1/records/{view.id}/file",
        ),
        "title": view.title,
        "summary": view.summary,
        "tags": view.tags,
        "status": view.status.value,
        "warnings": view.warnings,
        "error": None
        if view.error is None
        else ErrorOut(code=view.error.code, message=view.error.message),
        "retryable": view.retryable,
        "reminders": [LinkedReminderOut.from_view(r) for r in view.reminders],
        "reminder_suggestions": [
            ReminderSuggestionOut.from_view(s) for s in view.reminder_suggestions
        ],
        "captured_at": view.captured_at,
        "created_at": view.created_at,
        "processed_at": view.processed_at,
        "taken_at": view.taken_at,
        "album": None
        if view.album is None
        else AlbumLinkOut(id=str(view.album.id), title=view.album.title),
    }


class RecordDetailOut(RecordOut):
    """记录详情：记录视图 + 一段正文 + 按类型的附加信息。"""

    content: str = Field(description="从 contentOffset 开始的正文")
    content_offset: int
    content_total_chars: int = Field(description="正文总字数（码点）")
    content_next_offset: int | None = Field(description="还有下一段时给出")
    extras: dict[str, Any] = Field(
        description="audio（时长、分句）、web（最终地址、站点等）、pages（PDF 每页位置）、image（图片类型）"
    )

    @classmethod
    def from_detail(cls, detail: RecordDetail) -> "RecordDetailOut":
        """结果对象 → 响应。"""
        return cls(
            **_record_fields(detail.record),
            content=detail.content,
            content_offset=detail.content_offset,
            content_total_chars=detail.content_total_chars,
            content_next_offset=detail.content_next_offset,
            extras=dict(detail.extras),
        )


class MatchOut(ApiModel):
    """搜索命中。"""

    snippet: str = Field(description="命中片段（纯文本）")
    highlights: list[tuple[int, int]] = Field(
        description="高亮区间 [start, end)，按字符（Unicode 码点）计，相对 snippet"
    )
    score: float


class SearchItemOut(RecordOut):
    """搜索结果的一项。"""

    match: MatchOut

    @classmethod
    def from_hit(cls, hit: SearchHit) -> "SearchItemOut":
        """结果对象 → 响应。"""
        return cls(
            **_record_fields(hit.record),
            match=MatchOut(
                snippet=hit.match.snippet,
                highlights=hit.match.highlights,
                score=round(hit.match.score, 6),
            ),
        )


class RecordPageOut(ApiModel):
    """时间线 / 库列表的一页（不带 q）。"""

    items: list[RecordOut]
    total: int
    page: int
    page_size: int

    @classmethod
    def from_result(cls, result: RecordListResult) -> "RecordPageOut":
        """结果对象 → 响应。"""
        return cls(
            items=[RecordOut.from_view(v) for v in result.items],
            total=result.total,
            page=result.page,
            page_size=result.page_size,
        )


class SearchPageOut(ApiModel):
    """搜索结果的一页（带 q）。"""

    items: list[SearchItemOut]
    total: int = Field(description="结果数（最多 100）")
    page: int
    page_size: int
    degraded: list[str] = Field(description="含 vector 表示语义检索暂不可用，只按关键词搜")

    @classmethod
    def from_result(cls, result: SearchResult) -> "SearchPageOut":
        """结果对象 → 响应。"""
        return cls(
            items=[SearchItemOut.from_hit(h) for h in result.items],
            total=result.total,
            page=result.page,
            page_size=result.page_size,
            degraded=result.degraded,
        )


class DeleteRecordOut(ApiModel):
    """删除结果。"""

    reminders_cancelled: int = Field(description="一并取消的、还没触发的提醒数")
    reminders_kept: int = Field(description="保留的提醒数（已经响过、已完成的）")

    @classmethod
    def from_result(cls, result: DeleteResult) -> "DeleteRecordOut":
        """结果对象 → 响应。"""
        return cls(
            reminders_cancelled=result.reminders_cancelled, reminders_kept=result.reminders_kept
        )
