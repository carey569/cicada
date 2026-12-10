"""对话接口的请求、响应模型和 SSE 事件的 data，以及转换函数（JSON 字段 camelCase，时间是 UTC 的 RFC 3339）。"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import Field, field_validator

from cicada.assistant.app.conversations import ConversationDetail, ToolUse, TurnPage, TurnView
from cicada.assistant.app.kernel.approvals import ApprovalOutcome, PendingApproval
from cicada.assistant.app.ports import ConversationSummary
from cicada.assistant.domain.model import (
    MAX_MESSAGE_CHARS,
    CitationRef,
    Conversation,
    ReminderRef,
    Turn,
    Usage,
)
from cicada.platform.api import ApiModel, Page


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _utc_or_none(value: datetime | None) -> datetime | None:
    return None if value is None else value.astimezone(UTC)


# ---------------------------------------------------------------------------
# 请求
# ---------------------------------------------------------------------------


class SendMessageIn(ApiModel):
    """发一条消息。"""

    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS, description="用户的话，1–8000 字")

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("消息不能为空")
        return value


# ---------------------------------------------------------------------------
# 响应
# ---------------------------------------------------------------------------


class ModelOut(ApiModel):
    """会话绑定的模型。"""

    provider: str
    name: str


class ConversationOut(ApiModel):
    """一个会话。"""

    id: str
    title: str | None
    model: ModelOut
    created_at: datetime
    last_turn_at: datetime | None


class ConversationItemOut(ApiModel):
    """会话列表的一项。"""

    id: str
    title: str | None
    created_at: datetime
    last_turn_at: datetime | None
    preview: str | None = Field(description="最近一次完成的回答的开头")
    turn_count: int


class ToolUseOut(ApiModel):
    """本轮调用过的工具。"""

    name: str
    label: str
    ok: bool


class CitationOut(ApiModel):
    """一条引用；与 SSE ``citation`` 事件的 data 相同。"""

    record_id: str
    kind: str
    title: str
    snippet: str
    created_at: datetime


class ReminderRefOut(ApiModel):
    """本轮创建或修改的提醒；与 SSE ``reminder`` 事件的 data 相同。"""

    reminder_id: str
    title: str
    next_fire_at: datetime | None
    rrule: str | None


class TurnErrorOut(ApiModel):
    """失败或停止的原因。"""

    code: str
    message: str


class SensitiveItemOut(ApiModel):
    """要发出去的内容里的一处个人信息。"""

    text: str = Field(description="原样出现在 content 里的片段")
    kind: str = Field(description="类别，如「手机号」「姓名+病情」")


class ApprovalOut(ApiModel):
    """请用户确认的一次工具调用（SSE ``approval`` 事件，也出现在运行中轮次的 ``pendingApprovals`` 里）。"""

    call_id: str
    name: str = Field(description="工具名，如 web_search")
    question: str = Field(description="问用户的话")
    content: str = Field(description="实际要发出去的内容（如完整的搜索词）")
    items: list[SensitiveItemOut] = Field(description="其中的个人信息，界面上标出来")
    note: str = Field(description="补充说明，如隐私检查没有完成；没有时为空字符串")
    timeout_seconds: int = Field(description="多久不回应按不允许处理")


class TurnOut(ApiModel):
    """一轮。"""

    id: str
    status: Literal["running", "completed", "failed", "cancelled"]
    user_text: str = Field(description="用户原话（不含注入的当前时间等）")
    answer: str = Field(description="本轮所有助手消息正文按顺序拼接；失败的轮次为空")
    tools: list[ToolUseOut]
    citations: list[CitationOut]
    reminders: list[ReminderRefOut]
    error: TurnErrorOut | None
    started_at: datetime
    finished_at: datetime | None
    pending_approvals: list[ApprovalOut] = Field(
        default_factory=list,
        description="还在等用户确认的工具调用（只出现在会话详情里运行中的轮次上）",
    )


class ConversationDetailOut(ApiModel):
    """会话详情：最近 30 轮，按时间从旧到新。"""

    id: str
    title: str | None
    model: ModelOut
    created_at: datetime
    last_turn_at: datetime | None
    turns: list[TurnOut]
    has_more_turns: bool = Field(description="还有更早的轮次（用 /turns 分页取）")


class CancelTurnOut(ApiModel):
    """停止之后轮次的状态（已经结束的轮次返回它原来的状态）。"""

    turn_id: str
    status: Literal["running", "completed", "failed", "cancelled"]


# ---------------------------------------------------------------------------
# SSE 事件
# ---------------------------------------------------------------------------


class TurnEventOut(ApiModel):
    """``turn``。"""

    conversation_id: str
    turn_id: str


class ThinkingEventOut(ApiModel):
    """``thinking``（data 为 ``{}``）。"""


class TextEventOut(ApiModel):
    """``text``。"""

    delta: str


class ToolStartEventOut(ApiModel):
    """``tool_start``。"""

    call_id: str
    name: str
    label: str


class ToolEndEventOut(ApiModel):
    """``tool_end``。"""

    call_id: str
    name: str
    ok: bool


class ApprovalEndEventOut(ApiModel):
    """``approval_end``：用户回应了确认，或者超时。"""

    call_id: str
    outcome: Literal["allowed", "denied", "expired"]


class ResolveApprovalIn(ApiModel):
    """回应一条确认。"""

    allow: bool = Field(description="true 允许，false 不允许")


class ResolveApprovalOut(ApiModel):
    """记下的结果。"""

    call_id: str
    outcome: Literal["allowed", "denied"]


class UsageOut(ApiModel):
    """本轮所有步骤的用量合计。"""

    input_tokens: int
    cache_hit_tokens: int
    output_tokens: int


class DoneEventOut(ApiModel):
    """``done``。"""

    message_id: str | None
    usage: UsageOut


# ---------------------------------------------------------------------------
# 转换
# ---------------------------------------------------------------------------


def _id(value: int | None) -> str:
    return "" if value is None else str(value)


def conversation_out(conversation: Conversation) -> ConversationOut:
    """会话 → 响应。"""
    return ConversationOut(
        id=_id(conversation.id),
        title=conversation.title,
        model=ModelOut(provider=conversation.binding.provider, name=conversation.binding.model),
        created_at=_utc(conversation.created_at or datetime.now(UTC)),
        last_turn_at=_utc_or_none(conversation.last_turn_at),
    )


def conversation_item_out(summary: ConversationSummary) -> ConversationItemOut:
    """列表项 → 响应。"""
    c = summary.conversation
    return ConversationItemOut(
        id=_id(c.id),
        title=c.title,
        created_at=_utc(c.created_at or datetime.now(UTC)),
        last_turn_at=_utc_or_none(c.last_turn_at),
        preview=summary.preview,
        turn_count=summary.turn_count,
    )


def citation_out(ref: CitationRef) -> CitationOut:
    """引用 → 响应 / SSE data。"""
    return CitationOut(
        record_id=ref.record_id,
        kind=ref.kind,
        title=ref.title,
        snippet=ref.snippet,
        created_at=_utc(ref.created_at),
    )


def reminder_out(ref: ReminderRef) -> ReminderRefOut:
    """提醒 → 响应 / SSE data。"""
    return ReminderRefOut(
        reminder_id=ref.reminder_id,
        title=ref.title,
        next_fire_at=_utc_or_none(ref.next_fire_at),
        rrule=ref.rrule,
    )


def _tool_out(tool: ToolUse) -> ToolUseOut:
    return ToolUseOut(name=tool.name, label=tool.label, ok=tool.ok)


def approval_out(approval: PendingApproval) -> ApprovalOut:
    """一条确认 → 响应。"""
    request = approval.request
    return ApprovalOut(
        call_id=approval.call_id,
        name=approval.tool,
        question=request.question,
        content=request.content,
        items=[SensitiveItemOut(text=i.text, kind=i.kind) for i in request.items],
        note=request.note,
        timeout_seconds=round(approval.timeout_s),
    )


def resolve_out(call_id: str, outcome: ApprovalOutcome) -> ResolveApprovalOut:
    """回应结果 → 响应。"""
    return ResolveApprovalOut(
        call_id=call_id, outcome="allowed" if outcome is ApprovalOutcome.ALLOWED else "denied"
    )


def turn_out(view: TurnView) -> TurnOut:
    """一轮 → 响应。"""
    error = None
    if view.error_code is not None:
        error = TurnErrorOut(code=view.error_code, message=view.error_message or "")
    return TurnOut(
        id=str(view.id),
        status=view.status.value,
        user_text=view.user_text,
        answer=view.answer,
        tools=[_tool_out(t) for t in view.tools],
        citations=[citation_out(c) for c in view.citations],
        reminders=[reminder_out(r) for r in view.reminders],
        error=error,
        started_at=_utc(view.started_at),
        finished_at=_utc_or_none(view.finished_at),
        pending_approvals=[approval_out(a) for a in view.pending_approvals],
    )


def detail_out(detail: ConversationDetail) -> ConversationDetailOut:
    """会话详情 → 响应。"""
    base = conversation_out(detail.conversation)
    return ConversationDetailOut(
        id=base.id,
        title=base.title,
        model=base.model,
        created_at=base.created_at,
        last_turn_at=base.last_turn_at,
        turns=[turn_out(t) for t in detail.turns],
        has_more_turns=detail.has_more_turns,
    )


def turn_page_out(page: TurnPage) -> Page[TurnOut]:
    """轮次分页 → 响应。"""
    return Page[TurnOut](
        items=[turn_out(t) for t in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


def cancel_out(turn: Turn) -> CancelTurnOut:
    """停止结果 → 响应。"""
    return CancelTurnOut(turn_id=_id(turn.id), status=turn.status.value)


def usage_out(usage: Usage) -> UsageOut:
    """用量 → SSE data。"""
    return UsageOut(
        input_tokens=usage.input_tokens,
        cache_hit_tokens=usage.cache_hit_tokens,
        output_tokens=usage.output_tokens,
    )
